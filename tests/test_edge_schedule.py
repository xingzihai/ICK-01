"""Independent matching and precedence checks for the one-wave edge scheduler."""
from collections import defaultdict
from graphlib import TopologicalSorter
from itertools import permutations, product
import random
import unittest

from tools.array_multicast import prefill
from tools.edge_schedule import assign_resident, phase, sweep


# Only physical dimensions and interface timing are shared with the scheduler.
# A wave is 32 x (1024 bytes of signed codes + 32 bytes of FP32 scales).
PAYLOAD = 32 * (1024 + 32)
ROW_CYCLES = 16
FIRST_ROW = 4107
A_TRANSFER = 8 + 32 * 8
DRAIN = (8 * ROW_CYCLES * 8 * 4) // 256


def brute_matching(tasks):
    """Enumerate physical lane permutations, without state merging."""
    candidates = [lane for lane in range(8) if any(mask & (1 << lane) for mask in tasks)]
    winner = None
    for lanes in permutations(candidates, len(tasks)):
        if all(allowed & (1 << lane) for allowed, lane in zip(tasks, lanes)):
            mask = sum(1 << lane for lane in lanes)
            # All low, all high, or both. Then prefer the lowest bit mask.
            rank = 0 if mask < 16 else 1 if not (mask & 15) else 2
            key = (rank, mask, lanes)
            if winner is None or key < winner:
                winner = key
    return None if winner is None else dict(mask=winner[1], lanes=list(winner[2]))


def resource_graph(test, stage, policy, ports, stall):
    """Longest paths in a graph of explicit resource ownership intervals.

    Nodes represent clock boundaries. Unlike phase(), this model has separate
    DMA events for *each* 4 KiB output and builds the W loop independently of
    the A loop. Edges constrain successor time minus predecessor time.
    """
    head = stage['op'] == 'lm_head'
    columns = 1 if head else 32
    width = min(columns, ports)
    waves = 1 if head else 4
    rounds = stage['rounds']
    batches = columns // width
    steps = rounds * waves
    wave_at = []
    for r in range(rounds):
        order = list(range(waves))
        if policy in ('reverse', 'barrier') and r % 2:
            order.reverse()
        wave_at.extend(order)
    predecessors = defaultdict(list)
    origin = ('origin',)
    predecessors[origin] = []

    def after(event, earlier, delta=0):
        predecessors[event].append((earlier, delta))

    # One W source, two independent slots, global release only when the
    # last wave has committed in *every* column using that slot.
    for r in range(rounds):
        upload = ('w_start', r)
        after(upload, ('w_ready', r-1) if r else origin)
        if r >= 2:
            for batch in range(batches):
                after(upload, ('commit', (r-1)*waves-1, batch))
        after(('w_ready', r), upload, stage['w_dma_per_round'])

    # A DMA bursts are issued in wave-major order, reusing the local tag when
    # the next round turns around. Each batch writes distinct columns at once.
    a_requests = []
    previous = origin
    for step, wave in enumerate(wave_at):
        for batch in range(batches):
            complete = ('commit', step-1, batch) if step else origin
            tag_ready = ('a_ready', step, batch)
            if step and wave == wave_at[step-1]:
                after(tag_ready, complete)
            else:
                fill = ('a_start', step, batch)
                after(fill, previous)
                after(fill, complete)
                after(tag_ready, fill, A_TRANSFER)
                previous = tag_ready
                a_requests.append((step, batch))
            if policy == 'barrier':
                after(('barrier', step), tag_ready)

    # Each group has just one provisional row buffer. A new command may run
    # while the previous result is draining, up to its first possible write.
    previous = origin
    for step in range(steps):
        for batch in range(batches):
            issue = ('issue', step, batch)
            commit = ('commit', step, batch)
            after(issue, ('w_ready', step//waves))
            after(issue, ('barrier', step) if policy == 'barrier' else ('a_ready', step, batch))
            if step:
                after(issue, ('drained', step-1, (batch+1)*width-1), -FIRST_ROW)
            after(commit, issue, FIRST_ROW+ROW_CYCLES+stall)
            for col in range(batch*width, (batch+1)*width):
                transfer = ('tx', step, col)
                after(transfer, commit)
                after(transfer, previous)
                previous = ('drained', step, col)
                after(previous, transfer, DRAIN)

    graph = TopologicalSorter()
    for event, edges in predecessors.items():
        graph.add(event, *(previous for previous, _ in edges))
    times = {}
    for event in graph.static_order():
        times[event] = max((times[prev]+dt for prev, dt in predecessors[event]), default=0)

    # Recheck independent read/write leases in physical time and verify
    # token coverage at each physical group, including reverse round parity.
    occupied = defaultdict(list)
    covered = set()
    for r in range(rounds):
        start, end = times['w_start', r], times['w_ready', r]
        occupied['w_source'].append((start, end))
        occupied['w_slot', r % 2].append((start, end))
        occupied['w_slot', r % 2].append((end, max(
            times['commit', (r+1)*waves-1, b] for b in range(batches))))
    for step, batch in a_requests:
        start, end = times['a_start', step, batch], times['a_ready', step, batch]
        occupied['a_source'].append((start, end))
        occupied['a_bank', batch].append((start, end))
    for col in range(columns):
        batch = col // width
        for step, wave in enumerate(wave_at):
            start = times['issue', step, batch]
            end = times['commit', step, batch]
            tx = times['tx', step, col]
            delivered = times['drained', step, col]
            occupied['output_bus'].append((tx, delivered))
            occupied['provisional', col].append((start+FIRST_ROW, delivered))
            if col % width == 0:
                occupied['a_bank', batch].append((start, end))
            test.assertGreaterEqual(tx, end)
            test.assertGreaterEqual(start, times['w_ready', step//waves])
            covered.add((step//waves, col, wave))
    for resource, intervals in occupied.items():
        intervals.sort()
        for (_, end), (start, _) in zip(intervals, intervals[1:]):
            test.assertLessEqual(end, start, resource)
    test.assertEqual(covered, set(product(range(rounds), range(columns), range(waves))))
    n = len(a_requests) * width
    return dict(cycles=times['drained', steps-1, columns-1], commands=len(covered),
                a_loads=n, hits=len(covered)-n, source_B=n*PAYLOAD)


class EdgeScheduleTest(unittest.TestCase):
    def test_resident_backtracking_and_impossible_subsets(self):
        self.assertEqual(assign_resident([17, 1]), dict(mask=17, lanes=[4, 0]))
        self.assertEqual(assign_resident([17, 34]), dict(mask=3, lanes=[0, 1]))
        self.assertEqual(assign_resident([17, 16 | 32, 32 | 64]), dict(mask=112, lanes=[4, 5, 6]))
        self.assertEqual(assign_resident([255]*4), dict(mask=15, lanes=[0, 1, 2, 3]))
        self.assertEqual(assign_resident([255]*8), dict(mask=255, lanes=list(range(8))))
        # The global union covers all eight lanes, but tasks 0..2 share only two.
        self.assertIsNone(assign_resident([3, 3, 3, 252]))
        self.assertIsNone(assign_resident([128, 128]))

    def test_resident_brute_force_oracle(self):
        # Exhaust every nonempty choice over lanes 0, 1, 4, 7 for up to 3 tasks.
        masks = [sum((bit << lane) for bit, lane in zip(flags, (0, 1, 4, 7)))
                 for flags in product((0, 1), repeat=4) if any(flags)]
        for count in range(1, 4):
            for tasks in product(masks, repeat=count):
                self.assertEqual(assign_resident(tasks), brute_matching(tasks), tasks)
        rng = random.Random(718)
        for count in range(4, 9):
            for _ in range(8):
                tasks = [rng.randrange(1, 256) for _ in range(count)]
                original = tasks.copy()
                self.assertEqual(assign_resident(tasks), brute_matching(tasks), original)
                self.assertEqual(tasks, original)

    def test_reject_invalid_masks_and_services(self):
        for tasks in ([], [255]*9, [0], [1, -1], [256], [True], [False], [2.0], ['3']):
            with self.assertRaises(ValueError, msg=str(tasks)):
                assign_resident(tasks)
        good = dict(op='q', rounds=1, w_dma_per_round=16389)
        for option in (dict(policy='other'), dict(stall=-1), dict(stall=True), dict(stall=1.25),
                       *(dict(ports=p) for p in (0, 3, 8, True, 1.0, -1))):
            with self.assertRaises(ValueError, msg=str(option)):
                phase(good, **option)
        for key in ('rounds', 'w_dma_per_round'):
            for value in (0, -1, 1.0, True):
                with self.assertRaises(ValueError, msg=str((key, value))):
                    phase({**good, key: value})
        good_base = prefill()
        for field, value in [('rows', 4), ('clusters', 128), ('output_B_per_cycle', 16)]:
            with self.assertRaises(ValueError, msg=field):
                sweep({**good_base, field: value})

    def test_resource_precedence_and_two_slot_replacement(self):
        # First two rounds can preload independently, from the third round
        # onward a physical slot must be reclaimed after all columns commit.
        for policy, ports in product(('linear', 'reverse', 'barrier'), (1, 2, 4)):
            for rounds, w_time, stall in ((1, 16389, 0), (2, 16389, 0), (5, 16389, 128),
                                          (4, 22400, 0), (6, 16389, 5000)):
                stage = dict(op='q', rounds=rounds, w_dma_per_round=w_time)
                with self.subTest(policy=policy, ports=ports, stage=stage, stall=stall):
                    self.assertEqual(phase(stage, policy, ports, stall),
                                     resource_graph(self, stage, policy, ports, stall))

    def test_first_round_and_head_closed_form(self):
        body = dict(op='gate', rounds=1, w_dma_per_round=16389)
        # Eight parallel batches of four. With a barrier every subsequent
        # wave pays all eight bursts and the last step drains 32 groups.
        self.assertEqual(phase(body, 'barrier')['cycles'],
                         16389 + 4*4123 + 3*8*264 + 32*16)
        # Without barriers the final batch lags by seven A bursts; only
        # its own four drains remain after the last commit.
        self.assertEqual(phase(body)['cycles'], 16389 + 4*4123 + (3+7)*264 + 4*16)
        for count, w_time, stall in product((1, 2, 7, 1187), (4101, 4123, 6000), (0, 128)):
            head = dict(op='lm_head', rounds=count, w_dma_per_round=w_time)
            service = 4123+stall
            expected = w_time+service+(count-1)*max(service, w_time)+DRAIN
            for policy in ('reverse', 'linear', 'barrier'):
                self.assertEqual(phase(head, policy, ports=1, stall=stall),
                                 dict(cycles=expected, commands=count, a_loads=1,
                                      hits=count-1, source_B=PAYLOAD))

    def test_full_model_reverse_timeline(self):
        old = prefill()
        elapsed = old['kv_lookup_cycles'] + old['serial_merge_cycles']
        checked = {}
        for stage in old['stages']:
            # O and each independent down-projection K slice share geometry.
            key = stage['op'] == 'lm_head', stage['rounds'], stage['w_dma_per_round']
            if key not in checked:
                checked[key] = resource_graph(self, stage, 'reverse', 4, 0)
            self.assertEqual(checked[key], phase(stage), stage['op'])
            elapsed += stage['repeats'] * checked[key]['cycles']
        self.assertEqual(sweep(old)['cycles'], elapsed)
        self.assertEqual(elapsed, 281789623)

    def test_whole_prefill_conservation(self):
        old = prefill()
        body = [p for p in old['stages'] if p['op'] != 'lm_head']
        head, = [p for p in old['stages'] if p['op'] == 'lm_head']
        body_rounds = sum(p['repeats']*p['rounds'] for p in body)
        phases = sum(p['repeats'] for p in body)
        expected_cmds = 32*4*body_rounds+head['rounds']
        source_weights = (body_rounds+head['rounds'])*8*512*98
        for policy in ('linear', 'reverse', 'barrier'):
            count = 4*body_rounds if policy == 'linear' else 3*body_rounds+phases
            result = sweep(old, policy)
            self.assertEqual(result['weight_source_B'], source_weights)
            self.assertEqual(result['commands'], expected_cmds)
            self.assertEqual(result['loads'], 32*count+1)
            self.assertEqual(result['hits'], expected_cmds-result['loads'])
            self.assertEqual(result['activation_source_B'], result['loads']*PAYLOAD)
            self.assertEqual(result['extra_activation_B'], (32*count-32*4*phases)*PAYLOAD)
            self.assertEqual(result['output_staging_B'], 32*4096)
            self.assertGreaterEqual(result['cycles'], result['loads']//4*264)
            self.assertEqual(result['modeled_ms'], result['cycles']/250000)


if __name__ == '__main__':
    unittest.main()

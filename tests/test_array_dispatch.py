"""Reject non-causal, malformed or stale load descriptors before publication."""
import copy
import unittest
from tools.array_dispatch import bind
from tools.array_multicast import stripe_lines
from tools.decode_schedule import simulate


class ArrayDispatchTest(unittest.TestCase):
    def setUp(self):
        self.trace=[]
        simulate(trace=self.trace.append)
        self.index=[]
        offset=0
        for t in self.trace:
            n=t['clusters']
            width=((98*n+63)//64)*64
            self.index.append(dict(offset=offset,stride=width,tensor='mock',row=0,k=0,
                                   sha256='mock',**{k:t[k] for k in
                                   ('layer','phase','first_tile','clusters','slot')}))
            offset+=512*width

    def test_linked_sequence(self):
        plan=list(bind(self.index,self.trace))
        self.assertEqual(len(plan),1805)
        self.assertEqual(plan[-1]['clusters'],24)
        self.assertEqual(plan[-1]['offset']+plan[-1]['stride']*512,5794332672)
        for t in plan:
            self.assertEqual(t['first_w_tag']>>16,t['window']>>16)
            self.assertEqual(t['first_w_tag']&65535,t['first_tile'])

    def test_rejections(self):
        for i,k,v in [(2,'offset',0),(1,'slot',0),(0,'clusters',63),(2,'first_tile',0)]:
            index=copy.deepcopy(self.index[:4])
            index[i][k]=v
            with self.assertRaises(ValueError):
                list(bind(index,self.trace[:4]))
        for i,k,v in [(0,'activation',None),(1,'weight',[1,2]),(6,'kv',[1,2]),(6,'activation',None)]:
            trace=copy.deepcopy(self.trace[:8])
            trace[i][k]=v
            with self.assertRaises(ValueError):
                list(bind(self.index[:8],trace))

    def test_panels_crossing_stripe_boundaries(self):
        for i in range(64):
            for n in range(1,9):
                lines={((k//64)*6272+(k%64)*98+j)//64 for k in range(i,i+n) for j in range(98)}
                self.assertEqual(len(lines),stripe_lines(i,n))

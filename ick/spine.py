"""Pick already resident weight replicas for one v0.10 command."""

from math import isfinite

WEST = 0x33  # columns 0 and 1 in both rows
EAST = 0xcc


def assign_resident(choices, west_cost, east_cost):
    """Return one distinct lane per task, or None if this wave cannot issue.

    The caller must first filter each allowed mask for matching tile, epoch,
    slot, availability and any output constraints. Costs are incremental
    distribution estimates for this activation profile. No new copies or
    migrations are permitted. Results follow the caller's task order.
    """
    if not 1 <= len(choices) <= 8 or any(type(m) is not int or not 0 < m < 256 for m in choices):
        raise ValueError('expected 1 to 8 nonempty replica masks')
    if any(type(v) not in (int,float) or not isfinite(v) or v < 0 for v in (west_cost,east_cost)):
        raise ValueError('expected finite nonnegative branch costs')
    # At most C(8,4)=70 simultaneous states. For a fixed set of occupied
    # lanes future eligibility and cost are independent of the past assignment.
    states={0:()}
    for eligible in choices:
        next_states={}
        for used,prefix in states.items():
            free=eligible & ~used
            while free:
                bit=free & -free
                next_states.setdefault(used|bit,prefix+(bit.bit_length()-1,))
                free^=bit
        if not next_states:
            return None
        states=next_states

    def cost(mask):
        w,e=bool(mask & WEST),bool(mask & EAST)
        return (west_cost*w+east_cost*e,w+e,mask)

    mask=min(states,key=cost)
    return dict(mask=mask,lanes=list(states[mask]))

def stops(marks, dwells):
    """Add three milliseconds of guided movement for each millimeter between marks."""
    clock=0
    previous=0
    result=[]
    for mark,dwell in zip(marks,dwells,strict=True):
        clock+=(mark["position_mm"]-previous)*3
        result.append((mark,clock,dwell))
        clock+=dwell
        previous=mark["position_mm"]
    return result,clock


def retrace_stops(origin_position, steps):
    """Build a supplemental walk that turns back from the last visited mark.

    ``steps`` is the ordered read list of the retrace leg as ``(mark, dwell_ms)``:
    the first step is the missed mandatory mark reached by the backtrack from
    ``origin_position``. Movement still costs three milliseconds per millimetre
    of track, but distance is absolute because the leg first goes backwards and
    then forward again. Returns ``(parts, total_ms)`` with
    ``parts=[(mark, arrival_offset_ms, dwell_ms), ...]``.
    """
    clock=0
    previous=origin_position
    result=[]
    for mark,dwell in steps:
        clock+=abs(mark["position_mm"]-previous)*3
        arrival=clock
        result.append((mark,arrival,dwell))
        clock+=dwell
        previous=mark["position_mm"]
    return result,clock

set_endian("<")

SOR_BASE, SOR_STRIDE, SOR_COUNT = 0xB800, 0x80, 32
P1_X, P1_Y = 0x08, 0x0C
EN_X, EN_Y = 0x28, 0x2C

state = {
    "slot": None,
    "prev_r2": False,
    "prev_l2": False,
    "freeze_p1": False,
    "p1_lock": None,
}

def active_enemy_slots():
    slots = []
    for slot in range(2, SOR_COUNT):
        base = SOR_BASE + slot * SOR_STRIDE
        oid = read_u16(base)
        x = read_s16(base + EN_X)
        y = read_s16(base + EN_Y)
        if oid != 0 and x in range(1, 4096) and y in range(160, 460):
            slots.append((slot, base, oid, x, y))
    return slots

def discover_entities(direction=1):
    slots = active_enemy_slots()
    if not slots:
        log("[Possess] No active enemies in $FFB900..$FFC7FF (walk right to spawn thugs)")
        return
    slot_nums = [s[0] for s in slots]
    if state["slot"] in slot_nums:
        cur_i = slot_nums.index(state["slot"])
        next_i = (cur_i + direction) % len(slots)
    else:
        next_i = 0
    slot, base, oid, x, y = slots[next_i]
    state["slot"] = slot
    log(f"[Possess] Hijacked {next_i+1}/{len(slots)}: Slot #{slot} @ 0x{base:04X} (ID=0x{oid:04X}, X={x}, Y={y})")

def next_candidate():
    discover_entities(1)

def toggle_freeze_p1():
    state["freeze_p1"] = not state["freeze_p1"]
    if state["freeze_p1"] and read_u16(SOR_BASE) != 0:
        state["p1_lock"] = (read_s16(SOR_BASE + P1_X), read_s16(SOR_BASE + P1_Y))
    else:
        state["p1_lock"] = None
    log(f"[Possess] Freeze P1: {'ON' if state['freeze_p1'] else 'OFF'}")

def on_frame():
    p2 = get_input(2)
    if p2.get("r2") and not state["prev_r2"]:
        discover_entities(1)
    state["prev_r2"] = bool(p2.get("r2"))
    if p2.get("l2") and not state["prev_l2"]:
        discover_entities(-1)
    state["prev_l2"] = bool(p2.get("l2"))

    if state["freeze_p1"] and state["p1_lock"]:
        write_s16(SOR_BASE + P1_X, state["p1_lock"][0])
        write_s16(SOR_BASE + P1_Y, state["p1_lock"][1])

    if state["slot"] is None:
        return

    base = SOR_BASE + state["slot"] * SOR_STRIDE
    if read_u16(base) == 0:
        return

    dx = -1 if p2.get("left") else (1 if p2.get("right") else 0)
    dy = -1 if p2.get("up") else (1 if p2.get("down") else 0)

    if dx:
        write_s16(base + EN_X, read_s16(base + EN_X) + dx * 3)
    if dy:
        write_s16(base + EN_Y, max(240, min(420, read_s16(base + EN_Y) + dy * 3)))

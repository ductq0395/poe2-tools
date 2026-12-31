"""Test craft.py không cần game: khớp mod, kịch bản."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from poe2tools import craft as c  # noqa: E402

M = [("implicit", "SwordImplicitIntimidateOnKill1", [100]), ("explicit", "LocalAddedLightningDamageTwoHand7", [7, 120]),
     ("explicit", "Strength6", [25]), ("explicit", "IncreasedLife8", [121])]
r = c.parse_target("IncreasedLife >= 100\n# ghi chú\nMovementVelocity\n*Lightning* > 60")
assert [x["text"] for x in r] == ["IncreasedLife >= 100", "MovementVelocity", "*Lightning* > 60"]
assert c.evaluate(M, r, 1) == (True, ["IncreasedLife >= 100", "*Lightning* > 60"])
assert c.evaluate(M, r, 3)[0] is False
assert c.evaluate(M, c.parse_target("Intimidate"), 1)[0] is False, "implicit không tính"
assert c.evaluate(M, c.parse_target("IncreasedLife >= 130"), 1)[0] is False
assert c.evaluate(M, [], 1)[0] is False

s = c.parse_script("use Orb of Transmutation if rarity=normal\nuse Orb of Augmentation if rarity=magic and mods<2\n"
                   "use Regal Orb if rarity=magic\nstop if rarity=rare")
st = lambda rar, n: {"hit": False, "rarity": rar, "mods": [("explicit", f"M{i}", [1]) for i in range(n)]}  # noqa: E731
assert c.next_step(s, 0, st(0, 0))[0]["arg"] == "Orb of Transmutation"
assert c.next_step(s, 1, st(1, 1))[0]["arg"] == "Orb of Augmentation"
assert c.next_step(s, 2, st(1, 2))[0]["arg"] == "Regal Orb"
assert c.next_step(s, 3, st(2, 3))[0]["op"] == "stop"
s2 = c.parse_script("use Chaos Orb")
assert c.next_step(s2, 0, st(2, 4)) == (s2[0], 0)
s3 = c.parse_script("goto 3 if has Life\nuse Chaos Orb\nuse Exalted Orb if mods<6\nstop")
assert c.next_step(s3, 0, {"hit": False, "rarity": 2, "mods": [("explicit", "IncreasedLife8", [1])]})[0]["arg"] == "Exalted Orb"
for bad in ("đập", "use X if rarity=blue", "goto 9\nuse A", "stop"):
    try:
        c.parse_script(bad)
        raise AssertionError(bad)
    except c.CraftError:
        pass
try:
    c.next_step(c.parse_script("use A if rarity=rare"), 0, st(0, 0))
    raise AssertionError("lặp vô hạn")
except c.CraftError:
    pass
print("TẤT CẢ OK")

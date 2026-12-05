"""Stacking discs named outside the usual "(Disc 1)" tag. Reported: Policenauts on Saturn showed as
three games - its files are "Policenauts - English - Disc 1/2/3.chd" (a fan translation's names).
Also "D (USA) (Disc I)" / "(Disc II)": Roman numerals read as disc 9 (the letter i) and no disc.
Names that only contain the word (Discworld) or are separate games (Shining Force III's scenarios)
are left alone."""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import romlibrary as L

checks = 0


def ok(cond, msg=""):
    global checks
    assert cond, msg
    checks += 1


class It:
    def __init__(self, title, system="saturn"):
        self.title, self.system, self.key = title, system, f"{system}/{title}.chd"


names = ["Policenauts - English - Disc 2", "Policenauts - English - Disc 1", "Policenauts - English - Disc 3",
         "D (USA) (Disc II)", "D (USA) (Disc I)",
         "Enemy Zero (USA) (Disc 0)", "Enemy Zero (USA) (Disc 1)",
         "Shining Force III Scenario I", "Shining Force III Scenario II_V1.003",
         "Discworld (USA)", "Riven - Disc 2 of 5", "Riven - Disc 1 of 5", "Myst CD2", "Myst CD1",
         "Some Game (Side B)", "Some Game (Side A)"]
stacks = {s.key: s for s in L.build_stacks([It(n) for n in names])}


def discs(key):
    s = stacks[key]
    return [k.split("/", 1)[1][:-4] for k in s.versions[0]]


ok(discs("saturn/policenauts english") == ["Policenauts - English - Disc 1", "Policenauts - English - Disc 2",
                                            "Policenauts - English - Disc 3"], discs("saturn/policenauts english"))
ok(len(stacks["saturn/policenauts english"].versions) == 1, "one version, three discs")
ok(discs("saturn/d") == ["D (USA) (Disc I)", "D (USA) (Disc II)"], discs("saturn/d"))
ok(discs("saturn/riven") == ["Riven - Disc 1 of 5", "Riven - Disc 2 of 5"], discs("saturn/riven"))
ok(discs("saturn/myst") == ["Myst CD1", "Myst CD2"], discs("saturn/myst"))
ok(discs("saturn/some game") == ["Some Game (Side A)", "Some Game (Side B)"], "Side A / B are still letters")
ok(discs("saturn/enemy zero") == ["Enemy Zero (USA) (Disc 0)", "Enemy Zero (USA) (Disc 1)"], "")
ok("saturn/shining force iii scenario i" in stacks and "saturn/shining force iii scenario ii v1 003" in stacks,
   "separate games stay separate")
ok(len(stacks["saturn/discworld"].versions[0]) == 1 and L.disc_of("Discworld (USA)") is None, "")
ok(L.version_label("Policenauts - English - Disc 1") == "Policenauts - English", "")
ok(L.disc_of("D (USA) (Disc I)") == 1 and L.disc_of("D (USA) (Disc II)") == 2 and L.disc_of("X (Disc IV)") == 4, "")
print("discs named '- Disc 1', 'CD2', 'Disc 2 of 5' and Roman 'Disc II' stack in order; others untouched: ok")
print(f"all {checks} checks passed")

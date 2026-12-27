"""C1 study registration. The desired correspondence and legacy prediction are different tables."""

from __future__ import annotations

from dataclasses import dataclass

M4 = "sony_a7m4"
R2 = "sony_a7r2"
HINTS = (
    "SONY ILCE-7M4",
    "Sony ILCE-7M4",
    "SONY ILCE-7RM2",
    "Sony ILCE-7RM2",
    "Sony A7 IV",
    "Sony A7M4",
    "Sony Sony Alpha 7 IV",
    "Sony ILCE-7M3",
    "Sony FX3",
    "Sony ILCE-7M40",
    "Sony Unknown",
    "Sony ",
    "Sony ILCE-7M4X",
    "Sony ILCE-7M4 extra",
    "Sony A7 IVa",
    "Sony A7M40",
    "Sony Alpha 7 IV other",
    "",
    "Other ILCE-7M4",
    "Other A7M4",
    "Sony ILCE-7M4",
)
WANTED = (M4, M4, R2, R2, M4, M4, M4) + ("",) * 13 + (M4,)
LEGACY = (M4, M4, R2, R2) + (M4,) * 13 + ("", M4, M4, M4)
ALL = tuple(range(1, 22))
STAGES = {
    "Xoff": ALL,
    "Toff": ALL,
    "Noff": ALL,
    "Xexplicit": (2, 4),
    "Texplicit": (2, 4),
    "Tshort": (2,),
    "Xauto": ALL,
    "Tauto": ALL,
}


@dataclass(frozen=True)
class Case:
    stage: str
    number: int

    def __post_init__(self):
        if (
            type(self.number) is not int
            or self.stage not in STAGES
            or self.number not in STAGES[self.stage]
        ):
            raise ValueError("unregistered case")

    @property
    def code(self):
        return f"{self.number:02}"

    @property
    def hint(self):
        return HINTS[self.number - 1]

    @property
    def colour(self):
        return self.number != 21

    @property
    def recipe(self):
        if self.stage.endswith("explicit"):
            return M4 if self.number == 2 else R2
        return "off" if self.stage.endswith("off") else "auto"

    @property
    def chosen(self):
        if self.recipe == "off":
            return ""
        return LEGACY[self.number - 1] if self.recipe == "auto" else self.recipe

    @property
    def expected(self):
        return WANTED[self.number - 1] if self.recipe == "auto" else self.chosen

    @property
    def short(self):
        return self.stage == "Tshort"

    @property
    def applied(self):
        return bool(self.chosen) and self.colour

    @property
    def effective(self):
        return self.applied and not self.short


ORDER = tuple(Case(k, i) for k, numbers in STAGES.items() for i in numbers)

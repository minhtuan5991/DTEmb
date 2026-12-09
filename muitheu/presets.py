"""Starting recommendations, not material profiles validated by a sew-out."""
from __future__ import annotations

from dataclasses import dataclass, replace

from .models import DigitizeError, Settings


@dataclass(frozen=True)
class FabricPreset:
    id: str
    name: str
    description: str
    row_spacing_mm: float
    stitch_length_mm: float
    pull_compensation_mm: float
    underlay: bool
    stabilizer_note: str
    needle_note: str
    recommendation_note: str = "Gợi ý ban đầu cho chỉ 40 wt; cần thêu thử theo vải, chỉ và máy thực tế."

    @property
    def label(self) -> str:
        return self.name

    def settings_values(self, engine: str = "native") -> dict:
        values = {
            "row_spacing_mm": self.row_spacing_mm,
            "stitch_length_mm": self.stitch_length_mm,
            "underlay": self.underlay,
            "lock_stitches": True,
        }
        if hasattr(Settings, "pull_compensation_mm"):
            values["pull_compensation_mm"] = self.pull_compensation_mm
        return values


FABRIC_PRESETS = (
    FabricPreset(
        "cotton", "Cotton dệt thoi", "Vải ít co giãn; điểm bắt đầu cho logo màu phẳng.",
        0.40, 3.0, 0.15, True,
        "Chọn lớp lót phù hợp trọng lượng vải; thử cutaway hoặc tearaway trên mẫu vải.",
        "Tham khảo kim thêu 75/11; chọn đầu kim phù hợp sợi vải.",
    ),
    FabricPreset(
        "knit", "Thun / vải co giãn", "Mật độ nhẹ hơn để bắt đầu kiểm tra độ co và nhăn vải.",
        0.45, 3.0, 0.25, True,
        "Tham khảo cutaway; căng khung vừa đủ, tránh kéo giãn vải khi cố định.",
        "Tham khảo kim ballpoint 75/11; đối chiếu hướng dẫn máy và vải.",
    ),
    FabricPreset(
        "fleece", "Nỉ / fleece", "Điểm bắt đầu cho mặt vải có lông; chưa tạo lớp ép lông chuyên biệt.",
        0.45, 3.0, 0.30, True,
        "Tham khảo cutaway và màng phủ tan trong nước; kiểm tra độ chìm của mũi.",
        "Tham khảo kim 80/12; chọn theo độ dày vải và chỉ đang dùng.",
    ),
)
PRESETS = {preset.id: preset for preset in FABRIC_PRESETS}


def get_preset(preset_id: str) -> FabricPreset:
    try:
        return PRESETS[preset_id]
    except KeyError as error:
        raise DigitizeError("Preset vải không hợp lệ: chọn cotton, knit hoặc fleece.") from error


def apply_preset(settings: Settings, preset_id: str) -> Settings:
    """Apply numeric suggestions explicitly, preserving engine, size and colors."""
    preset = get_preset(preset_id)
    updated = replace(settings, **preset.settings_values(getattr(settings, "engine", "native")))
    updated.validate()
    return updated

"""Core data models and alert metadata for War Thunder Bitching Betty."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional

KMH_TO_MPH = 0.6213711922
MPH_TO_KMH = 1.609344


def format_speed(kmh: float, speed_unit: str = "kmh") -> str:
    if speed_unit == "mph":
        return f"{kmh * KMH_TO_MPH:.0f} mph"
    return f"{kmh:.0f} km/h"


class AlertId:
    WING_RIP = "wing_rip"
    STALL = "stall"
    OVER_G = "over_g"
    HIGH_AOA = "high_aoa"
    GEAR_OVERSPEED = "gear_overspeed"
    WATER_OVERHEAT = "water_overheat"
    OIL_OVERHEAT = "oil_overheat"
    LOW_FUEL = "low_fuel"


@dataclass(frozen=True)
class AlertDefinition:
    alert_id: str
    priority: int
    severity: str  # "critical" | "warning" | "caution"
    label: str
    short_label: str
    default_phrase: str
    chime_style: str
    default_sustain_sec: float
    default_cooldown_sec: float


ALERT_DEFINITIONS: dict[str, AlertDefinition] = {
    AlertId.WING_RIP: AlertDefinition(
        alert_id=AlertId.WING_RIP,
        priority=100,
        severity="critical",
        label="WING RIP / OVERSPEED",
        short_label="OVERSPEED",
        default_phrase="Overspeed! Overspeed!",
        chime_style="overspeed",
        default_sustain_sec=0.2,
        default_cooldown_sec=2.5,
    ),
    AlertId.STALL: AlertDefinition(
        alert_id=AlertId.STALL,
        priority=95,
        severity="critical",
        label="IMPENDING STALL",
        short_label="STALL",
        default_phrase="Stall! Stall!",
        chime_style="stall",
        default_sustain_sec=0.35,
        default_cooldown_sec=2.5,
    ),
    AlertId.OVER_G: AlertDefinition(
        alert_id=AlertId.OVER_G,
        priority=85,
        severity="warning",
        label="OVER-G LIMIT",
        short_label="OVER-G",
        default_phrase="Over G! Over G!",
        chime_style="aoa",
        default_sustain_sec=0.4,
        default_cooldown_sec=3.5,
    ),
    AlertId.HIGH_AOA: AlertDefinition(
        alert_id=AlertId.HIGH_AOA,
        priority=80,
        severity="warning",
        label="HIGH ANGLE OF ATTACK",
        short_label="HIGH AoA",
        default_phrase="Angle of attack! High alpha!",
        chime_style="aoa",
        default_sustain_sec=0.35,
        default_cooldown_sec=4.0,
    ),
    AlertId.GEAR_OVERSPEED: AlertDefinition(
        alert_id=AlertId.GEAR_OVERSPEED,
        priority=75,
        severity="warning",
        label="GEAR OVERSPEED",
        short_label="GEAR",
        default_phrase="Gear! Retract landing gear!",
        chime_style="gear",
        default_sustain_sec=0.4,
        default_cooldown_sec=4.0,
    ),
    AlertId.WATER_OVERHEAT: AlertDefinition(
        alert_id=AlertId.WATER_OVERHEAT,
        priority=60,
        severity="caution",
        label="COOLANT OVERHEAT",
        short_label="COOLANT",
        default_phrase="Engine coolant overheat!",
        chime_style="caution",
        default_sustain_sec=1.5,
        default_cooldown_sec=12.0,
    ),
    AlertId.OIL_OVERHEAT: AlertDefinition(
        alert_id=AlertId.OIL_OVERHEAT,
        priority=55,
        severity="caution",
        label="OIL OVERHEAT",
        short_label="OIL TEMP",
        default_phrase="Oil temperature high!",
        chime_style="caution",
        default_sustain_sec=1.5,
        default_cooldown_sec=12.0,
    ),
    AlertId.LOW_FUEL: AlertDefinition(
        alert_id=AlertId.LOW_FUEL,
        priority=50,
        severity="caution",
        label="BINGO / LOW FUEL",
        short_label="LOW FUEL",
        default_phrase="Bingo fuel! Low fuel!",
        chime_style="caution",
        default_sustain_sec=2.0,
        default_cooldown_sec=20.0,
    ),
}

ORDERED_ALERT_IDS: list[str] = [
    AlertId.WING_RIP,
    AlertId.STALL,
    AlertId.OVER_G,
    AlertId.HIGH_AOA,
    AlertId.GEAR_OVERSPEED,
    AlertId.WATER_OVERHEAT,
    AlertId.OIL_OVERHEAT,
    AlertId.LOW_FUEL,
]

MALE_PHRASES: dict[str, str] = {
    AlertId.WING_RIP: "Overspeed! Overspeed! Throttle back!",
    AlertId.STALL: "Stall warning! Nose down!",
    AlertId.OVER_G: "Over G! Ease off the stick!",
    AlertId.HIGH_AOA: "High alpha! Watch your angle of attack!",
    AlertId.GEAR_OVERSPEED: "Check gear! Retract landing gear!",
    AlertId.WATER_OVERHEAT: "Caution! Coolant overheat!",
    AlertId.OIL_OVERHEAT: "Caution! Oil temperature critical!",
    AlertId.LOW_FUEL: "Bingo fuel! Return to base!",
}

NEURAL_VOICES: list[dict[str, str]] = [
    {"id": "en-US-AriaNeural", "label": "Aria — Tactical Cockpit Betty (US Female)"},
    {"id": "en-US-MichelleNeural", "label": "Michelle — Crisp Flight Deck (US Female)"},
    {"id": "en-US-EmmaNeural", "label": "Emma — Clear Natural (US Female)"},
    {"id": "en-US-AvaNeural", "label": "Ava — Expressive Natural (US Female)"},
    {"id": "en-US-JennyNeural", "label": "Jenny — Clear Avionics (US Female)"},
    {"id": "en-GB-HollieNeural", "label": "Hollie — RAF Cockpit Betty (UK Female)"},
    {"id": "en-US-ChristopherNeural", "label": "Christopher — Tactical Authority (US Male)"},
    {"id": "en-US-AndrewNeural", "label": "Andrew — Warm Confident (US Male)"},
    {"id": "en-US-GuyNeural", "label": "Guy — Urgent WSO (US Male)"},
    {"id": "en-GB-OliverNeural", "label": "Oliver — RAF Tactical (UK Male)"},
]


@dataclass
class TelemetrySnapshot:
    timestamp: float
    connected: bool = False
    valid: bool = False
    indicators_valid: bool = False
    army: str = ""
    aircraft_type: str = ""
    ias_kmh: float = 0.0
    tas_kmh: float = 0.0
    mach: float = 0.0
    aoa_deg: float = 0.0
    aos_deg: float = 0.0
    g_load: float = 1.0
    altitude_m: float = 0.0
    vertical_speed_ms: float = 0.0
    gear_pct: Optional[float] = None
    flaps_pct: Optional[float] = None
    airbrake_pct: Optional[float] = None
    fuel_kg: Optional[float] = None
    fuel_max_kg: Optional[float] = None
    fuel_pct: Optional[float] = None
    oil_temps_c: dict[int, float] = field(default_factory=dict)
    water_temps_c: dict[int, float] = field(default_factory=dict)
    max_oil_temp_c: Optional[float] = None
    hottest_oil_engine: Optional[int] = None
    max_water_temp_c: Optional[float] = None
    hottest_water_engine: Optional[int] = None
    max_rpm: Optional[float] = None
    source: str = "war_thunder"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["oil_temps_c"] = {str(k): v for k, v in self.oil_temps_c.items()}
        data["water_temps_c"] = {str(k): v for k, v in self.water_temps_c.items()}
        return data


@dataclass
class AlertStatus:
    alert_id: str
    active: bool = False
    triggered_at: Optional[float] = None
    last_played_at: Optional[float] = None
    value_text: str = ""
    severity: str = "caution"
    priority: int = 50
    label: str = ""
    short_label: str = ""
    audio_source: str = "generated"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AlertEvent:
    timestamp: float
    alert_id: str
    kind: str  # "triggered" | "cleared" | "test" | "info"
    message: str
    audio_source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AppSettings:
    wt_url: str = "http://127.0.0.1:8111"
    poll_hz: float = 10.0
    web_host: str = "127.0.0.1"
    web_port: int = 8765
    volume: float = 0.85
    muted: bool = False
    active_voice_pack: str = "default"
    tts_engine: str = "neural"
    neural_voice: str = "en-US-AriaNeural"
    sapi_voice: str = "Microsoft Zira Desktop"
    speech_rate: int = 1
    radio_filter: bool = True
    include_chimes: bool = True
    open_browser: bool = True
    manual_profile: str = ""
    speed_unit: str = "kmh"
    auto_check_updates: bool = True
    update_repo: str = "TheOogieBoogie/WarThunderAudioWarning"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppSettings":
        defaults = cls()
        kwargs: dict[str, Any] = {}
        for field_name in defaults.__dataclass_fields__:
            if field_name in data:
                kwargs[field_name] = data[field_name]
        return cls(**kwargs)

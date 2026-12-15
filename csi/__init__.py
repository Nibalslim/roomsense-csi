"""RoomSense CSI -- Python core.

Network intrusion / presence detection from WiFi Channel State Information
(amplitude + phase per subcarrier), with no packet-payload inspection.

Data honesty: without ESP32 hardware, all frames come from
:mod:`csi.simulator` and are labeled ``source="simulated"`` end to end.
Real frames arrive via :mod:`csi.esp32_receiver` with ``source="esp32"``.
"""

from .alerts import AlertConfig, AlertNotifier
from .connection import ConnectionTracker, system_status
from .detector import Classification, CSIDetector, DetectionEvent, DetectionResult
from .esp32_receiver import SerialReceiver, UDPReceiver, parse_frame
from .processing import WindowFeatures, extract_features
from .simulator import CSIFrame, CSISimulator, Scenario, generate_scenario

__all__ = [
    "CSIFrame",
    "CSISimulator",
    "Scenario",
    "generate_scenario",
    "WindowFeatures",
    "extract_features",
    "Classification",
    "CSIDetector",
    "DetectionEvent",
    "DetectionResult",
    "UDPReceiver",
    "SerialReceiver",
    "parse_frame",
    "AlertConfig",
    "AlertNotifier",
    "ConnectionTracker",
    "system_status",
]

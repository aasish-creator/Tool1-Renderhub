"""A bridge knows how to find one render program on a PC and how to start it for one task."""
from .max_bridge import MaxBridge
from .unreal_bridge import UnrealBridge
from .vantage_bridge import VantageBridge

BRIDGES = {"max": MaxBridge(), "unreal": UnrealBridge(), "vantage": VantageBridge()}

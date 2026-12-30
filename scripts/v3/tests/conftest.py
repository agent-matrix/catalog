import sys
from pathlib import Path

V3 = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(V3), str(V3.parent)]

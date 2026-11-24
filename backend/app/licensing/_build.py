"""Build flavour. Committed as "dev"; the release Docker stage rewrites it to "release".

It is a constant on purpose: no environment variable or setting may change it at runtime.
"""

from typing import Literal

BUILD: Literal["dev", "release"] = "dev"

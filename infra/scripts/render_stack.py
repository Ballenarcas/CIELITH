"""Print the production stack with the exact images of BACKEND_IMAGE and FRONTEND_IMAGE."""

import os
import re
from pathlib import Path

stack = (Path(__file__).parents[2] / "docker-compose.prod.yml").read_text(encoding="utf-8")
for name in ("BACKEND_IMAGE", "FRONTEND_IMAGE"):
    image = os.environ[name]
    if not re.fullmatch(r"[\w./-]+(:[\w.-]+)?@sha256:[0-9a-f]{64}", image):
        raise SystemExit(f"{name} is not an image with its digest: {image}")
    stack, found = re.subn(r"\$\{" + name + r":\?[^}]*\}", image, stack)
    if found != 1:
        raise SystemExit(f"{name} is {found} times in the stack")
_, _, body = stack.partition("\nname:")
print("# Written by the release workflow from docker-compose.prod.yml. Do not edit.\nname:" + body, end="")

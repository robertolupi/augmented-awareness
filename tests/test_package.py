import os
import subprocess
import sys


def test_import_disables_pydantic_ai_banner():
    env = os.environ.copy()
    env.pop("PYDANTIC_AI_NO_BANNER", None)
    subprocess.run(
        [sys.executable, "-c", "import aww, os; assert os.environ['PYDANTIC_AI_NO_BANNER'] == '1'"],
        env=env,
        check=True,
    )

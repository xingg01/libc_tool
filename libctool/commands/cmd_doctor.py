"""libctool: commands / cmd_doctor."""

import sys

from ..core.doctor import (
    print_doctor_report,
    run_doctor,
)


def run_doctor_command(_args, _parser):
    report = run_doctor()
    print_doctor_report(report)
    if not report['ok']:
        sys.exit(1)

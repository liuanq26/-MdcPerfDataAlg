import sys

USAGE = """\
oldcal_check has two entry points:

    ./oldcal_submit.exe 260918 [260920]     submit jobs (stateless, always resubmit)
    ./oldcal_check.exe  260918 [260920]     collect + check + report
"""


def main():
    sys.stderr.write(USAGE)
    return 2


if __name__ == "__main__":
    sys.exit(main())

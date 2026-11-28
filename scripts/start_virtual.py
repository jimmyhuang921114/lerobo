"""Run the Isaac Sim scene and the control container until either exits."""
import sys

from physical.run_real_pair import supervise


if __name__ == "__main__":
    sys.exit(supervise([["bash", sys.argv[1]], sys.argv[2:]]))

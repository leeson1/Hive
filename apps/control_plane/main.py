from pathlib import Path

from hive_control_plane.control_plane.bootstrap import bootstrap_control_plane


def main() -> None:
    root = Path.cwd()
    bootstrap_control_plane(root)


if __name__ == "__main__":
    main()

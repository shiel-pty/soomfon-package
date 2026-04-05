import sys

if '--daemon' in sys.argv:
    from .daemon import main
else:
    from .gui import main

main()

"""The `fleet` command: the program's main.

It is the one place allowed to assemble everything (it builds the app for
`fleet serve`), so it sits above `entry/` rather than inside it.

    main.py    everyday commands: serve, run, ask, ls, log, approve, ...
    setup.py   getting a machine into the fleet: setup, discover, pair, connect, autostart
"""

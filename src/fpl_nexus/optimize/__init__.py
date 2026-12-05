"""FPL Nexus phase 4: multi-week transfer, chip and lineup plans (shadow).

`problem` gathers the start and each candidate's forecasts and simulated
weeks, `solver` finds plans with one integer program per mode, `legal`
replays each plan by FPL's rules, `rescore` scores it on simulated draws,
and `plan` runs the whole thing from the command line.
"""

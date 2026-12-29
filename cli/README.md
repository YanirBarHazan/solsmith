# solsmith (command line)

`solsmith` drives the SolidWorks on your Windows PC from a terminal or an AI agent: read the open model, change its
design values, run Python build scripts with the SolSmith library, take snapshots, check assemblies, export a BOM.
It is the same engine as the SolSmith Claude plugin and the Claude tab.

    pip install git+https://github.com/YanirBarHazan/solsmith@v2.9.2
    solsmith card
    solsmith skill      # where SKILL.md is: the design method for agents

Needs Windows, SolidWorks 2019 or later (open), and Python 3.10+. It sends nothing over the network.

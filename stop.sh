#!/usr/bin/env bash
# Stop everything, including the persistent scsynth and livepath processes.
pkill -f -- '-m synthloop\.core'; pkill -f -- '-m synthloop\.livepath'; pkill -x scsynth
true

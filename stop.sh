#!/usr/bin/env bash
# Stop everything, including the persistent scsynth and livepath processes.
systemctl --user stop synthloop 2>/dev/null
pkill -f -- '-m synthloop\.core'; pkill -f -- '-m synthloop\.livepath'; pkill -x scsynth
true

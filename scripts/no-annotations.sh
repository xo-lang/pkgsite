#!/bin/bash
# Runs a command with GitHub Actions workflow commands turned off, so a line
# it prints such as ::warning:: or ::error:: stays plain log text and does
# not become an annotation on the run. The unit tests drive build.py through
# failures on purpose, and their ::warning:: lines read as real failed
# builds (task #1241, run 47143059962). The command's exit status is kept.
set -u
token=$(head -c 16 /dev/urandom | od -An -tx1 | tr -d ' \n')
echo "::stop-commands::$token"
"$@"
rc=$?
echo "::$token::"
exit $rc

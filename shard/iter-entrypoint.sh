#!/bin/sh
# Starts iter inside its container.
#
# iter's program files stay in the image under /opt/iter. The files iter is
# allowed to rewrite while it runs (its prompt, tools, channels and context
# transformations) and its saved state live in /work, a volume that survives
# restarts. They are copied there the first time the volume is used.
set -e
cd /work
if [ ! -e prompt.txt ]; then
    cp -r /opt/iter/prompt.txt /opt/iter/reprogramming.txt \
          /opt/iter/tools /opt/iter/channels /opt/iter/transformations .
fi
exec python /opt/iter/iter.py

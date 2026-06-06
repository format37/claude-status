#!/bin/bash
docker logs -f --tail "${1:-100}" claude-status-relay

#!/bin/bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y "linux-modules-extra-$(uname -r)" rdma-core ibverbs-utils perftest
modprobe mlx5_ib
# Accept Weave's lease and classless overlay routes through the real host PF.
cat > /etc/systemd/network/20-svpc-host.network <<'NET'
[Match]
Name=ens18np0
[Network]
DHCP=ipv4
LinkLocalAddressing=no
[DHCPv4]
UseRoutes=yes
NET
networkctl reload
networkctl reconfigure ens18np0

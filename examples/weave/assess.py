#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Report functional coverage separately from unchanged upstream threshold results."""
import json, math, re, sys
from pathlib import Path
r=json.loads(Path(sys.argv[1]).read_text())[0]
assert r['SuiteConfig']['DryRun'] is False, 'dry runs are not functional evidence'
assert r['PreRunStats']=={'TotalSpecs':450,'SpecsThatWillRun':28}
rows=[]
for s in r['SpecReports']:
 if s.get('LeafNodeType')!='It' or 'Weave Physical testcases' not in s.get('ContainerHierarchyTexts',[]):continue
 f=s.get('Failure',{});msg=f.get('Message','');name=s['LeafNodeText'];state=s['State'];kind=state
 if state=='failed' and f.get('Location',{}).get('FileName','').endswith('/test/utils/netshoot/netshoot.go'):
  iperf=re.search(r'^bitrate is below .*8.* Gbit/sec\nExpected\n    <float64>: ([^\n]+)\nto be >=\n    <float64>: 8e\+09$',msg)
  rdma=re.search(r'^ib_write_bw average ([0-9.]+) Gbit/sec is not above threshold 300.00 Gbit/sec',msg)
  if 'iperf cross-node' in name and iperf:
   rate=float(iperf[1]);kind='accepted throughput failure' if math.isfinite(rate) and rate>0 else state
  elif 'ib_write_bw' in name and rdma:
   rate=float(rdma[1]);kind='accepted throughput failure' if math.isfinite(rate) and rate>0 else state
 rows.append({'name':name,'context':s['ContainerHierarchyTexts'][-1],'upstreamState':state,'assessment':kind,'failure':msg})
assert len(rows)==28, len(rows)
complete=all(x['assessment'] in ('passed','accepted throughput failure') for x in rows)
print(json.dumps({'upstreamSuiteSucceeded':r['SuiteSucceeded'],'all28ExecutedWithOnlyAcceptedThroughputFailures':complete,'passed':sum(x['upstreamState']=='passed' for x in rows),'acceptedThroughputFailures':sum(x['assessment']=='accepted throughput failure' for x in rows),'specs':rows},indent=2))

if not complete:
 sys.exit(1)

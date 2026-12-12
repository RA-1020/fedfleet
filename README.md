# FedFleet

Communication-efficient federated learning on a hybrid multicloud (SE-315 Cloud Computing, NUST SEECS).

Each site keeps a **frozen, pre-trained backbone** and trains only a small **task head**. Only the head travels to the aggregator and back: **28,248 bytes per update instead of 1,847,058 (98.47% less)**. This repo is the Layer 1 starter: aggregation service (Σ), node service (N), per-round communication metrics, checkpoints, and dropout tolerance.

Built on **Flower 1.38.0**. Many Flower tutorials online use the older API and will not match this code.

## 1. Setup (macOS, Apple Silicon)

Commands in this README contain no `#` comments, because zsh (the macOS default shell) treats `#` in a typed command as an argument unless `interactivecomments` is on.

If you do not have the code yet, clone the repository root (not a `/tree/main` URL):

```bash
git clone https://github.com/RA-1020/fedfleet.git
cd fedfleet
```

Then, inside the `fedfleet` folder:

```bash
uv venv --python 3.12
source .venv/bin/activate
uv pip install -e .
echo 'export FLWR_DISABLE_RUNTIME_DEPENDENCY_INSTALLATION=1' >> ~/.zshrc
export FLWR_DISABLE_RUNTIME_DEPENDENCY_INSTALLATION=1
```

The environment variable matters: by default Flower 1.38 reinstalls the app's dependencies (including PyTorch) into a fresh environment for every run. With it set, runs use this venv. The `echo` line makes it permanent for new terminals; the `export` line sets it in the current one.

If a conda environment is active (the prompt shows `(base)`), run `conda deactivate` before activating the venv so the two do not mix.

If you ever started a run before setting the variable, restart the local SuperLink so it picks it up:

```bash
pkill -f flower-superlink
```

## 2. Check the communication numbers

```bash
python scripts/count_bytes.py
```

## 3. Run a simulation (all sites on one machine)

Set the number of simulated sites once (repeat it if the local SuperLink restarts), then run:

```bash
flwr federation simulation-config --num-supernodes 3
flwr run . --stream --run-config "num-server-rounds=5"
```

Each round prints a line such as:

```
[FedFleet] round 2: 3/3 nodes, 28,248 B per update, 84,744 B up, 2.7 s, acc=0.39
```

Compare with the full-model baseline:

```bash
flwr run . --stream --run-config 'num-server-rounds=5 head-only=false metrics-dir="~/fedfleet-runs-full"'
```

Without real data and a pre-trained backbone, the code uses synthetic signals and a random backbone. That tests the plumbing; the accuracy numbers mean nothing yet (see section 6).

`global_acc` is measured by the aggregator on a fixed public test set, so the convergence curve stays comparable even when sites drop out. `site_acc` is the average of the sites' own local test sets, which changes with whoever is online.

If you see `ActorPool is empty` or the wrong number of nodes, the local SuperLink has restarted and lost its settings: run the `simulation-config` command again.

## 4. Run in deployment mode (separate aggregator and site processes)

This is the same topology the cloud deployment uses: a SuperLink plus independent SuperNodes.

Add the connection settings once:

```bash
cat deploy/flwr-config-snippet.toml >> ~/.flwr/config.toml
```

Start a SuperLink and two SuperNodes, then run training against them:

```bash
scripts/run_local.sh 2
flwr run . fedfleet-local --stream --run-config "num-server-rounds=6 min-nodes=1 round-timeout=25.0"
```

Each site gets its own Flower folder (`~/.flwr-sites/site-<i>`), so sites on one machine never race each other while unpacking the app. To point sites at the cloud aggregator instead, use `scripts/run_sites.sh fedfleet-agg 2`.

Stop everything when finished:

```bash
scripts/stop_local.sh
```

In Flower 1.38 the Control API that `flwr run` talks to is an HTTP API on port **8000** (not the older gRPC port 9093). The Fleet API that SuperNodes connect to is on **9092**.

## 5. Dropout demo: the instructor's whiteboard

With the deployment from section 4 running a long run (`num-server-rounds=10`), open a second terminal:

Take site 1 offline:

```bash
scripts/kill_node.sh 1
```

The next round finishes with 1/2 nodes. Then bring site 1 back; it rejoins at the following round:

```bash
scripts/start_node.sh 1 2
```

With the cloud aggregator, add its name: `scripts/start_node.sh 1 2 fedfleet-agg`.

`min-nodes=1` lets a round finish with a single site; `round-timeout` is how long the aggregator waits for a slow or missing site. Each round line shows `sites online` (sites the aggregator currently sees, out of the most it has seen) and `replied` (sites that answered this round). A site counts as offline once it misses heartbeats, which can take up to about a minute.

## 6. Real data and a real backbone

Use your own copy of **RadioML 2016.10a** (`RML2016.10a_dict.pkl`, about 600 MB). It is a public dataset from DeepSig, released for non-commercial use (cite O'Shea and West, 2016). Copy it into the project; do not move it out of other projects that use it.

```bash
mkdir -p ~/fedfleet/data
cp /path/to/RML2016.10a_dict.pkl ~/fedfleet/data/
```

Check it is the expected file (220 keys, each 1000 x 2 x 128):

```bash
python -c "import pickle; d = pickle.load(open('data/RML2016.10a_dict.pkl', 'rb'), encoding='latin1'); k = next(iter(d)); print(len(d), k, d[k].shape)"
```

The first run converts all samples to spectrograms and caches them next to the file (`RML2016.10a_dict.pkl.spectrograms.pt`, about 450 MB), so later rounds start quickly. `data/` is excluded from git.

Pre-train and freeze the backbone on the public pre-training split (Mac GPU via MPS, or Kaggle):

```bash
python scripts/pretrain_backbone.py --data-path ~/fedfleet/data/RML2016.10a_dict.pkl --epochs 15
```

Export the aggregator's public test split. The aggregator gets only this small file, never the sites' data:

```bash
python scripts/export_public_test.py --data-path ~/fedfleet/data/RML2016.10a_dict.pkl
ssh ubuntu@fedfleet-agg mkdir -p fedfleet/data
rsync -av data/radioml_public_test.pt ubuntu@fedfleet-agg:~/fedfleet/data/
rsync -av backbone.pt ubuntu@fedfleet-agg:~/fedfleet/
```

The backbone must be the same file on every machine (same path, `~/fedfleet/backbone.pt`), because the aggregator evaluates with it. When syncing code to the VM, copy only the files git tracks (run it in `~/fedfleet`), so no site data, keys, certificates or local OpenTofu state reach the aggregator:

```bash
git ls-files -z | rsync -a --from0 --files-from=- ./ ubuntu@fedfleet-agg:~/fedfleet/
```

Train with the cloud aggregator, two sites on the Mac:

```bash
scripts/run_sites.sh fedfleet-agg 2
flwr run . fedfleet-cloud --stream --run-config 'data-path="~/fedfleet/data/RML2016.10a_dict.pkl" public-data-path="~/fedfleet/data/radioml_public_test.pt" backbone-path="~/fedfleet/backbone.pt" site-eval=false'
```

Write paths with `~/` as shown. Flower runs the app from a copy in its own folder, so relative paths are not found, and `~/` works on machines with different home folders (your Mac and the VM).

## 6a. Tasks: training something other than radio signals

What a federation learns is a **task plug-in**, chosen per run with `task=`. The platform
(aggregation, SecAgg+, DP, compression, checkpoints, metering) is the same for every task.

| task | data | model | what travels per site per round |
|---|---|---|---|
| `radioml-vit` (default) | RadioML 2016.10a spectrograms, 11 classes | frozen Tiny ViT + small head | 28,248 B (head only) |
| `cifar10-cnn` | CIFAR-10 photos, 10 classes | 3-layer CNN, all weights trained | 756,700 B (int8: 190,270 B) |

```bash
python3 scripts/fetch_dataset.py cifar10          # 163 MB, MD5-checked, into ~/fedfleet-data
flwr run . local --stream --run-config \
  'task="cifar10-cnn" data-path="~/fedfleet-data/cifar-10-python.tar.gz" compression="int8"'
```

With `data-path` empty each task uses synthetic data (CI runs both tasks this way). A
checkpoint records its task, and resuming it under another task is refused. To add a task,
write one module in `fedfleet/tasks/` with the interface described in
`fedfleet/tasks/__init__.py` and add it to `TASKS`; Flower ships the app folder to the sites
with every run, so the sites need the data, not new code installed.

## 6b. Your own model on each site's own data (task `model-spec`)

No code is uploaded. A model is a **description**: JSON listing standard layers (`conv2d`,
`maxpool2d`, `avgpool2d`, `globalavgpool2d`, `flatten`, `linear`, `layernorm`, `relu`, `gelu`,
`tanh`, `dropout`), checked and sized by `fedfleet/spec.py` and built by FedFleet's own code
(`fedfleet/tasks/model_spec.py`). Limits: 32 layers, 5,000,000 parameters.

```json
{"name": "xray-cnn", "input": [1, 64, 64], "classes": ["normal", "pneumonia"],
 "layers": [{"type": "conv2d", "out": 16, "padding": 1}, {"type": "relu"}, {"type": "maxpool2d"},
            {"type": "flatten"}, {"type": "linear", "out": 2}]}
```

1. The operator submits it (`POST /specs`) and approves it (`POST /specs/<hash>/approve`).
2. **Each site decides for itself**, on the site, in its own policy file
   (`~/.fedfleet-site/policy.json`, never seen or changed by the aggregator):
   ```bash
   python -m fedfleet.site_cli init --name hospital-a
   python -m fedfleet.site_cli add-dataset xray /data/xray --format image-folder   # or csv, npz
   python -m fedfleet.site_cli approve xray-cnn.json       # shows layers, size, hash; asks
   ```
   An approval covers one exact description: the site hashes what it receives, so any change
   needs a new approval. A site without a policy file runs only the built-in tasks, as before.
3. A run names the description and the dataset: `POST /runs` with `"task": "model-spec",
   "spec_hash": ..., "dataset": "xray"`. A site that has not approved it, or has no dataset of
   that name, refuses before opening any data; the aggregator logs the reason for that site
   and round and aggregates the sites that agreed.

**A site's privacy floor.** A site can also refuse any run, of any task, that is less private
than it accepts, as NVIDIA FLARE's per-site privacy policies do:
```bash
python -m fedfleet.site_cli privacy --min-noise 1.0 --dp-mode local --max-epsilon 10
```
`--dp-mode local` means the noise must be added on the site, so the site need not trust the
aggregator; `--max-epsilon` means the run must stop before epsilon passes it; `--require-secagg`
means the aggregator may only see masked updates. CI runs a model-spec federation in which one
site has not approved the description and must refuse with its reason logged.

Accuracy is measured on `~/fedfleet-data/<dataset>-test.npz` on the aggregator if the operator
put one there, otherwise on the sites' own 20% test splits (weighted). DP and SecAgg+ switch
site evaluation off, so with them the aggregator test file is required.

Who can put code on the sites: only a run started on the aggregator's control port (8000),
which the tailnet policy opens to the owner's account alone; the control API starts runs from
the FedFleet code installed on the aggregator. Flower's `--trusted-entities` app signing is not
used: in Flower 1.38 its signatures come only from Flower Hub, so self-hosted apps would be
refused.

FedFleet runs **one federation at a time** (two runs on the same sites slow each other and make
every timing and cost wrong); a second request is refused, or queued with `queue_if_busy`.

## 6c. A new site joins (another organisation, its own data)

On the new site (Python 3.11+, FedFleet installed at the commit the kit names, Tailscale):
```bash
python -m fedfleet.site_cli init --name hospital-a        # makes this site's key pair; prints the public key
```
It also prints the key's fingerprint. The site owner sends the public key to a FedFleet
operator, who adds the site in the console (Sites, Add a site: `POST /joins`, with the site's data
residency) and is shown the key's fingerprint. The operator asks the owner to read out the
fingerprint from `python -m fedfleet.site_cli public-key` and approves only if they match
(`POST /joins/<id>/approve`): a key swapped on the way would otherwise take the site's place. The
control API registers the key with Flower and returns a startup kit, once. Then, on the site:
```bash
python -m fedfleet.site_cli setup --kit kit.json           # checks the kit is for this key
sudo tailscale up --auth-key=... --advertise-tags=tag:guest-site,tag:residency-apac --hostname=fedfleet-hospital-a
~/.fedfleet-site/run-site.sh                               # the site, with its own key and policy
python -m fedfleet.site_cli add-dataset ...; ... approve ... # its data and the models it accepts
```
Removing a site (Sites, Remove: `POST /sites/<name>/remove`) unregisters its key, so it can no
longer connect as a site; remove its machine (`fedfleet-<site>`) from the tailnet in Tailscale's
admin console too. That stays manual on purpose: deleting devices automatically would need a
Tailscale credential allowed to delete any device, the aggregator included.

What a joined site can reach: the aggregator's site port only (`tag:guest-site` opens nothing;
its residency tag opens port 9092 on aggregators in its region; the tailnet policy's tests say
so). A joined site trains only described models on its own datasets (no `partition-id`); the
operator removes it with `POST /sites/<name>/remove`.

**What a site still has to trust.** Flower sends the app's code from the aggregator to the
sites with every run, so a site runs the FedFleet code the operator deployed, and its policy
is enforced by that code. The policy protects a site from model authors it does not trust,
not from a malicious operator. Closing that gap would need the site to check the app's hash
outside Flower's ClientApp (for example in its own `--isolation process` runner) before
running it; this is not built. Flower's own app signing (`--trusted-entities`) only verifies
apps from Flower Hub.

## 7. TLS and site authentication

The aggregator encrypts every connection with TLS, and only sites whose public key has been registered may join. The scripts switch to secure mode automatically when the files exist: the launcher when `certificates/server.pem` is present on the VM, and the site scripts when `certificates/ca.pem` and `keys/site-<i>.key` are present on the Mac.

Make the certificate authority and the aggregator's certificate on the Mac (use the VM's Tailscale IP):

```bash
deploy/tls/make_certs.sh fedfleet-agg 100.69.230.89
```

`certificates/ca.key` never leaves the Mac. Copy only the aggregator's three files to the VM and restart it:

```bash
ssh ubuntu@fedfleet-agg mkdir -p fedfleet/certificates
rsync -av certificates/server.pem certificates/server.key certificates/ca.pem ubuntu@fedfleet-agg:~/fedfleet/certificates/
ssh ubuntu@fedfleet-agg sudo systemctl restart fedfleet-superlink
```

Give each site an identity key, add a secure connection, and register the sites' public keys:

```bash
python deploy/tls/make_site_key.py site-0
python deploy/tls/make_site_key.py site-1
cat >> ~/.flwr/config.toml << 'EOT'

[superlink.fedfleet-secure]
address = "fedfleet-agg:8000"
root-certificates = "/Users/ra/fedfleet/certificates/ca.pem"
EOT
flwr supernode register keys/site-0.pub fedfleet-secure --name site-0
flwr supernode register keys/site-1.pub fedfleet-secure --name site-1
flwr supernode list fedfleet-secure
```

Then train exactly as before, using the `fedfleet-secure` connection. `certificates/` and `keys/` are excluded from git, and the sync command above excludes them from the VM.

## 8. Docker (local)

```bash
docker compose -f deploy/local/docker-compose.yml up --build
flwr run . fedfleet-docker --stream
```

The Docker files mirror the process setup from section 4. The process setup was tested; the Docker build was not, so expect to fix small issues on the first try.

## Data splits

All splits are fixed by a seed and disjoint:

| Split | Share | Used for |
| --- | --- | --- |
| Pre-training | 15% | Training the backbone once, before federation |
| Public test | 5% | The aggregator's convergence curve (`global_acc`) |
| Sites | 80% | Divided between sites (Dirichlet, non-IID); each keeps 80% train, 20% local test |

## Metrics

Every round appends one JSON line to `<metrics-dir>/rounds.jsonl` (default `~/fedfleet-runs`):

| Field | Meaning |
| --- | --- |
| `nodes_online`, `nodes_registered` | Sites currently online, out of the most seen |
| `nodes_asked`, `nodes_replied`, `nodes_dropped` | Participation and dropouts within the round |
| `bytes_per_update`, `bytes_down`, `bytes_up` | Communication volume |
| `train_round_seconds` | Time from sending the round to aggregating it |
| `global_acc`, `global_loss` | Accuracy on the fixed public test set |
| `train_loss`, `eval_acc`, `eval_loss` | Training loss and the sites' own test accuracy |

A checkpoint (`latest_checkpoint.pt`) is written after every round. Restart with `--run-config "resume=true"` to continue from it.

## Configuration (`pyproject.toml`, `[tool.flwr.app.config]`)

| Key | Default | Purpose |
| --- | --- | --- |
| `head-only` | `true` | Exchange only the task head (`false` = full-model baseline) |
| `site-eval` | `true` | Sites also evaluate on their own data. `false` skips that exchange; in deployment mode each exchange costs about 3 s because Flower polls for replies every 3 s |
| `num-server-rounds` | 10 | Rounds per run |
| `min-nodes` | 2 | Minimum sites for a round to proceed |
| `round-timeout` | 120 | Seconds to wait for slow or offline sites |
| `local-epochs`, `batch-size`, `lr` | 1, 64, 0.005 | Local training |
| `dirichlet-alpha` | 0.5 | How non-IID the site partitions are |
| `data-path`, `backbone-path` | empty | Real data and pre-trained backbone |
| `public-data-path` | empty | The aggregator's public test file (from `scripts/export_public_test.py`), so it never needs site data |
| `metrics-dir` | `~/fedfleet-runs` | Metrics and checkpoints |
| `dp`, `dp-mode` | `false`, `central` | Differential privacy with clipping at the sites. `central`: the aggregator adds noise of std z·C/n to the mean, epsilon for the federation. `local`: each site adds noise of std z·C to its own update before sending and the aggregator adds none; epsilon is per site, accounted as a Gaussian with multiplier z/2 (two clipped updates can be 2C apart). `local` is not available with `secagg` |
| `dp-noise-multiplier`, `dp-clip-norm`, `dp-delta`, `dp-max-epsilon` | 1.0, 1.5, 1e-5, 0 | z, C, delta, and an optional epsilon budget (the run stops before a round would pass it) |

## Layout

```
fedfleet/          the Python package
  model.py           tiny ViT: backbone (frozen) + task head (exchanged)
  data.py            RadioML -> spectrograms, Dirichlet split, synthetic fallback
  task.py            local train / evaluate
  client_app.py      node service (N)
  server_app.py      aggregation service (Σ)
  comms.py           FedAvg + communication metrics + checkpoints
  cost.py            provider and customer cost per round
tests/             unit and integration tests
scripts/           cloud up and down, runs, drills, experiments, reports, checks
deploy/            one folder per service or platform (Helm chart in deploy/helm/fedfleet/)
results/           experiment results with manifests, and figures
docs/              release checklist, tagging standard, decision records
```

Why there is no top-level `charts/`, `operator/` or `web/`: see
[docs/decisions/0001-repository-layout.md](docs/decisions/0001-repository-layout.md).

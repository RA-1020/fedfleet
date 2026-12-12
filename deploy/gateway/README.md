# FedFleet gateway (WBS 12.1, minimal)

A Cloudflare Worker in front of the control API (`deploy/control_api`). It passes only these
routes: `GET /healthz`, `GET /status`, `GET /runs`, `GET /runs/<name>`, `POST /runs`, and for
the console `POST /runs/<name>/stop`, `GET /tasks`, `GET /sites`, `GET /overview`,
`GET /estimate` (the only route whose query string is passed on, and only letters, digits and
`_=&.-`), `POST /operations/site2`, the model description routes (`/specs`, 12,000-byte bodies)
the join routes (`/joins`, `/joins/<id>/approve|reject`, `/sites/<name>/remove`) and
`GET /metrics/<run>`, `GET /alerts`, `GET /audit` for the console's Metrics and Operations pages.
It also serves the console itself (below). For each API request it:

1. checks who is calling: the Cloudflare Access sign-in (a person, or the scripts' service
   token; see "Sign-in with Cloudflare Access" below). Before Access it was a shared
   `Authorization: Bearer <API_TOKEN>`; that token was retired on 12 Dec 2026;
2. applies a rate limit per caller IP: 10 writes (POST) a minute, and separately 120 reads
   (GET) a minute so the console can poll `/overview` every few seconds;
3. forwards to the control API through a **Workers VPC Service**: a Cloudflare Tunnel run by
   `cloudflared` on the Oracle VM, which connects outward only. The API has no public address
   and the VM opens no inbound port. The Worker adds `X-FedFleet-Origin-Key` (secret
   `ORIGIN_KEY`, the same value as on the VM), and never passes the caller's token upstream.

Workers VPC was in beta (free on all plans) when this was built. Without a domain, a named
public tunnel hostname is not possible, which is why the VPC binding is used.

## How Cloudflare Access was set up (12 Dec 2026)

The Zero Trust dashboard asks for a payment card even for the free plan, so Access was set up
through Cloudflare's API instead, with a 7-day API token limited to three Access permissions
(Organizations, Identity Providers and Groups; Apps and Policies; Service Tokens; all Edit). No
card was entered. In order, all `POST https://api.cloudflare.com/client/v4/accounts/<account>`:

1. `/access/organizations` with `{"name":"FedFleet","auth_domain":"fedfleet-ra.cloudflareaccess.com"}`.
   This enables Access on the account (a read before it answered "Access is not enabled").
2. `/access/identity_providers` with `{"name":"Email one-time PIN","type":"onetimepin","config":{}}`:
   people sign in with a code sent to their email.
3. `/access/service_tokens` with `{"name":"fedfleet-scripts","duration":"8760h"}`: the scripts'
   token, written straight to `~/.fedfleet-access-client-id` and `~/.fedfleet-access-client-secret`
   (mode 600) without being shown; expires 12 Dec 2027.
4. `/access/apps`: a self-hosted application for `fedfleet-gateway.fedfleet-ra.workers.dev`
   (session 24 h, only the one-time PIN), with two policies: allow the team's emails, and
   non-identity for the service token. Its AUD tag and the team domain are in `wrangler.toml`.

Who may sign in is the application's allow policy (change it with `PUT /access/apps/<id>` or in
the Zero Trust dashboard); what they may do is `/etc/fedfleet/roles.json` on the aggregator.
Preview addresses are turned off (`preview_urls = false`), so the protected address is the only one.

## The console

The console (`deploy/console`) is static files served by this Worker under `/console/`, from
Workers static assets (`[assets]` in `wrangler.toml`, `run_worker_first` so the Worker adds a
strict content security policy and cache headers). The console and the API share one address,
so the browser's calls are same-origin: Cloudflare Access signs the person in for both, its
cookie goes with every call and the browser never holds a token. Console files never reach the
control API. Without Access configured, the console loads but its calls are refused (401): it
is meant to be used with per-person sign-in. A browser opening the gateway's own address is sent
to `/console/`. Build it before every deploy:

```
npm --prefix deploy/console ci && npm --prefix deploy/console run build
cd deploy/gateway && npx wrangler deploy
```

Tests: `node deploy/gateway/test.mjs` (fake binding, limiter and assets).

Set-up, in order (details in the main plan doc):
1. `npx wrangler tunnel create fedfleet-agg` (prints the tunnel id).
2. Install `cloudflared` on the VM and run the tunnel as a service with its token.
3. `npx wrangler vpc service create fedfleet-control-api --type http --tunnel-id <id> --ipv4 127.0.0.1 --http-port 8088`,
   then put the printed service id into `wrangler.toml`.
4. `npx wrangler deploy`, then `wrangler secret put ORIGIN_KEY` (piped from the VM) and `API_TOKEN`.

## Sign-in with Cloudflare Access (per person)

Without Access the gateway has one shared token. With it, every person signs in as themselves
and the control API gives them a role:

1. Cloudflare dashboard > Workers & Pages > fedfleet-gateway > Settings > Domains & Routes >
   `workers.dev` > **Enable Cloudflare Access**. Allow the team's emails (one-time PIN or GitHub
   login). Note the **team domain** and the **AUD tag** it shows.
2. Put them in `wrangler.toml` `[vars]` (`TEAM_DOMAIN`, `POLICY_AUD`, and `ALLOW_API_TOKEN = "1"`
   for the switch-over), then `npx wrangler deploy`. The gateway checks the Access JWT itself
   (`src/access.js`: RS256 against the team's keys, issuer, audience, expiry), as Cloudflare's
   docs require, and passes the verified email to the API as `X-FedFleet-User`.
3. For scripts: Zero Trust > Access > Service credentials > create a service token, add it to
   the Access policy (Service Auth), and save its id and secret on the Mac as
   `~/.fedfleet-access-client-id` and `~/.fedfleet-access-client-secret` (mode 600). The
   scripts send them (`scripts/_gateway_auth.sh`, `_gateway_auth.py`).
4. On the aggregator, `/etc/fedfleet/roles.json` (mode 644, owner root):
   `{"operators": ["you@example.com", "service:<service token client id>"]}`. Everyone else
   who can sign in is a member (sees everything, submits model descriptions, asks to join).
5. When everything works, remove `ALLOW_API_TOKEN` and redeploy: the shared token stops working.
   Then delete it: `npx wrangler secret delete API_TOKEN` and the laptop's `~/.fedfleet-api-token`
   (done 12 Dec 2026; the gateway refused it from the Access switch-over the same day).

The rate limits then count per signed-in person, not per address.

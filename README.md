# Wayline

Wayline builds on the **[Namma Yatri mobility backend](https://github.com/nammayatri/nammayatri)** and credits its original contributors. This project is distributed under the **[GNU Affero General Public License v3](LICENSE)**.

## Project credits

- **Namma Yatri contributors** developed the [Haskell mobility services](mobility/README.md). This distribution uses [upstream revision aa14457](https://github.com/nammayatri/nammayatri/tree/aa14457152a8c1df9d3f7b1fbbe7f50f0fed9ee3) and preserves the original copyright notices.
- **Wayline** adds the [Django rider and dispatch portal](portal/dispatch), workspace permissions, ride booking integration, deployment configuration and a redesigned API documentation interface. These changes are dated 2027-01-01.

## Overview

Wayline provides browser workspaces for riders, dispatchers and drivers. Operators can publish fixed INR fares, configure distance pricing and enable automatic driver assignment. Riders can compare available fares, verify the vehicle and plate, supply a six-digit pickup PIN, follow trip progress, rate a completed ride and rebook. Routes without a quote require a manual price agreement. Riders pay drivers directly.

Drivers see their assigned trips, mark arrival, enter the pickup PIN and complete the ride. Five failed PIN attempts require cancellation and rebooking. A driver can share their latest GPS point while the trip page stays open. Rider details refresh every 12 seconds, hide positions older than 90 seconds and link to OpenStreetMap. The portal clears coordinates when sharing is stopped successfully or the trip ends. Dispatchers see all trips in their workspace.

## Run locally

From the portal directory, using Python 3.13:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python manage.py migrate
.\.venv\Scripts\python manage.py add_member "City Fleet" operator --dispatcher
.\.venv\Scripts\python manage.py add_member "City Fleet" rider
.\.venv\Scripts\python manage.py runserver 127.0.0.1:8000
```

Open http://127.0.0.1:8000. Dispatchers can invite individual riders with a single-use link valid for 72 hours. The provisioning command prompts privately for each password. Run `python manage.py test dispatch` with the project interpreter for tenant access, workflow, CSRF and integration tests. For the application source link, copy the exact release ZIP to `portal/source.zip`.

## Deployment

The Compose definition runs the web portal behind Caddy with PostgreSQL on the internal network. Set WAYLINE_HOST to your DNS hostname, WAYLINE_SECRET to a persistent random application secret, PGPASSWORD to a strong database password and WAYLINE_SOURCE_ZIP to the absolute path of the complete source ZIP for the deployed version. Supply secrets through the host environment or a secret manager. In the release root:

```sh
docker compose build
docker compose up -d --wait db
docker compose run --rm app python manage.py migrate
docker compose run --rm app python manage.py add_member "City Fleet" operator --dispatcher
docker compose run --rm app python manage.py add_member "City Fleet" driver01 --vehicle "Green sedan" --plate "DEMO 42" --service-class City
docker compose run --rm app python manage.py set_fare "City Fleet" "Nagpur Junction" "Airport" City 220
docker compose run --rm app python manage.py set_fare "City Fleet" "Nagpur Junction" "Airport" Comfort 320
docker compose up -d --wait
```

Use Compose 2.24 or newer. Set a persistent WAYLINE_SECRET with at least 50 random characters. From the extracted project root set WAYLINE_SOURCE_ZIP to the release ZIP outside the extracted folder. Supply the environment variables through your deployment environment. Replace example vehicle data and sample prices with verified fleet records. Fares are directional. The member command prints your workspace number. Configure a separate driver account per person. Run the portal suite on an isolated test database using `docker compose run --rm -e WAYLINE_ENV=local app python manage.py test dispatch`. The Compose database role can create test databases. Use separate runtime and migration roles for managed production deployments.

The readiness probe at `/ready/` checks the trip table and the source archive. HTTPS is terminated at Caddy. The app assumes an HTTPS edge and runs with a read-only filesystem. Subdomain-wide HSTS and preload are disabled pending review of the deployment domain. Review the two corresponding Django deployment warnings with the domain owner.

Publish ports 80 and 443 for Caddy certificate issuance. The supplied database is single-node. For managed PostgreSQL provide PGHOST, PGPORT, PGDATABASE, PGUSER, PGPASSWORD and PGSSLMODE=verify-full with the appropriate trusted CA. Run migrations once per release before starting replicas. Terminate TLS at a trusted edge and keep the Waitress listener private. Configure ingress rate limits for sign-in and phone verification. Schedule expired session cleanup with `manage.py clearsessions`. Establish database backups and exercise restoration before serving customer data.

## Automatic dispatch

Register verified coordinates with `docker compose run --rm app python manage.py add_stop "City Fleet" "Nagpur Junction" LATITUDE LONGITUDE`. Match the spelling of the pickup in the fare table. Drivers can choose **Go online** to accept the next eligible ride. The portal checks GPS every 15 seconds. Each fixed or distance-priced request uses the closest available driver within 5 km by straight-line distance, limited to the same workspace and exact service class. Availability expires after 45 seconds without an update. Going offline, signing out or being assigned clears the position. Expired availability records are swept on subsequent driver updates.

Driver updates also check pending rides for five minutes after booking. Manual dispatch remains available for older requests, unmapped pickups and vehicles without a service class. Dispatchers should verify vehicle suitability when assigning unclassified drivers. Automatic assignment never publishes a driver's waiting position to riders. Drivers can share their location separately on the active trip.

## Routing and pricing

Set `WAYLINE_ROUTING_1_URL` to an HTTPS OSRM-compatible server root. The portal calls `GET /route/v1/driving/{longitude,latitude};{longitude,latitude}` for two registered stops, with an optional `WAYLINE_ROUTING_1_API_KEY` sent as an X-API-Key header. Replace 1 with the workspace number. Travel time excludes pickup and traffic delays. Results are cached for five minutes per application process.

Set `WAYLINE_ROUTING_1_TARIFFS` to a JSON object such as `{"City":[45,14],"Comfort":[65,18]}` for base INR and INR per km. Route-specific fixed fares take precedence. Distance quotes round up to whole rupees and expire after ten minutes. If routing is unavailable, fixed fares still work and unpriced requests go to dispatch. Production rates and coordinates must come from the operator.

## Mobility connection

Copy [providers.env.example](providers.env.example) to the ignored file `providers.env`. Replace 1 with the workspace number in each variable. The optional API key is sent as the server-side `X-API-Key` header if the gateway requires one. Leave the three values blank for manual dispatch. Restart with `docker compose up -d --force-recreate app` after changes. The upstream operator handles SMS delivery. Network phone authentication is limited to three sends and five verification attempts per member per 15 minutes.

The original Haskell services and their own setup instructions are in [mobility](mobility/README.md). Compose starts the Wayline portal, database and edge proxy. Provision the rider platform independently. For a workspace ID N, pass WAYLINE_RIDER_N_URL (HTTPS rider API base including its version prefix) and WAYLINE_RIDER_N_MERCHANT (operator merchant short ID) into the app container. The portal uses POST /auth, POST /auth/{authId}/verify and GET /rideBooking/list. Tokens stay in server-side sessions. A configured SMS provider and a rider account with bookings are needed for a live verification. Network bookings and manually dispatched requests have separate lifecycles.

### Network booking

The connector also calls `POST /rideSearch`, `GET /rideSearch/{searchId}/results` and `POST /rideSearch/quotes/{quoteId}/confirm`. Route searches and confirmations need the live rider service, merchant configuration and a verified account. A confirmation request can create a real booking.

For connected cab bookings, provision at least two verified pickup locations with `python manage.py add_stop "City Fleet" "Stop name" LATITUDE LONGITUDE`. The rider selects stops, searches for on-demand cab quotes, reviews the fare and explicitly confirms a quote. Confirmation references are unique per workspace and search to prevent a repeated click from placing a second booking. A timeout after submission requires reconciliation in Network rides. The connector supports direct cab quotes. Providers returning estimates that need a separate driver-selection flow require additional integration.

### Local verification

On PostgreSQL 18.7, a loopback run created 2,000 synthetic accounts across 40 workspaces. With 32 concurrent clients and eight Waitress worker threads it completed 2,000 authenticated trip creations and 2,000 trip-board reads in 63.7 seconds. The 95th percentile was 732 ms for writes and 673 ms for reads. This workload used preauthenticated sessions and manual dispatch. OTP delivery, physical drivers, external provider latency and peak network traffic were outside the measurement. The portal exposes /ready/ for database readiness probes.

## Release status

The rider and driver native clients are maintained in a separate upstream repository and are outside this distribution.

The portal is a staging candidate. Public launch requires merchant and routing integration tests, monitoring, production backup verification and load tests covering peak rider traffic, status refreshes and location updates. Traffic-aware estimates, background tracking, integrated payments, recurring SaaS billing and emergency response are outside this release. The earlier HTTP measurement covers the original dispatch flow only.


#!/usr/bin/env bash
# Start test: runs the add-on image against a fake Home Assistant (ci/fake_ha.py)
# and checks that the app connects, loads the full state and serves the Hue API,
# including the light list with a colour light (fractional hs values from HA),
# the control path (Hue state changes arrive as Home Assistant service calls) and
# discovery (mDNS and SSDP answers, ci/discovery_check.py) and a segment strip
# (LED strip exported as zone lights, sent as one mqtt.publish with segment_colors).
# The data directory is seeded with an API user so the light list can be read
# without pairing.
#
# Usage: ci/start_test.sh <image> [token]
#   token defaults to the one the fake accepts; pass another to check that the
#   test fails (negative test).
set -uo pipefail

IMAGE="${1:?image required}"
TOKEN="${2:-ci-token}"
NET=ehue-ci
TIMEOUT=90
CI_DIR="$(cd "$(dirname "$0")" && pwd)"
USER_ID=ci-user
DATA_DIR=""

cleanup() {
  docker rm -f ehue-app ehue-fakeha >/dev/null 2>&1
  docker network rm "$NET" >/dev/null 2>&1
  if [ -n "$DATA_DIR" ]; then rm -rf "$DATA_DIR"; fi
}
fail() {
  echo "::error::Start test failed: $*"
  echo "----- fake Home Assistant log -----"; docker logs ehue-fakeha 2>&1 | tail -50
  echo "----- app log -----"; docker logs ehue-app 2>&1 | tail -150
  exit 1
}
trap cleanup EXIT
cleanup

# seed the data directory with an API user (same layout as a paired app)
DATA_DIR=$(mktemp -d)
chmod 777 "$DATA_DIR"
cat > "$DATA_DIR/emulated_hue.json" <<EOF
{"users": {"$USER_ID": {"name": "ci#start_test", "clientkey": "00000000000000000000000000000000",
  "create date": "2026-01-01T00:00:00", "username": "$USER_ID"}},
 "segment_strips": [{"entity_id": "light.test_strip", "mqtt_topic": "zigbee2mqtt/Test Strip",
  "segments": 10, "zones": 3}]}
EOF

docker network create "$NET" >/dev/null
docker run -d --name ehue-fakeha --network "$NET" \
  -v "$CI_DIR:/ci:ro" --entrypoint python "$IMAGE" /ci/fake_ha.py >/dev/null
docker run -d --name ehue-app --network "$NET" \
  -p 8080:80 -p 8443:443 \
  -v "$DATA_DIR:/tmp/ehue-data" \
  -e HASS_URL=http://ehue-fakeha:8123 -e HASS_TOKEN="$TOKEN" \
  -e DATA_DIR=/tmp/ehue-data -e VERBOSE=true \
  "$IMAGE" >/dev/null

# wait until both APIs answer with a bridge config
ready=false
for _ in $(seq 1 "$TIMEOUT"); do
  if ! docker ps -q -f name=ehue-app -f status=running | grep -q .; then
    fail "app container exited"
  fi
  http=$(curl -fs --max-time 2 http://localhost:8080/api/nouser/config || true)
  https=$(curl -fsk --max-time 2 https://localhost:8443/api/nouser/config || true)
  if jq -e '.bridgeid and .mac' <<<"$http" >/dev/null 2>&1 \
    && jq -e '.bridgeid and .mac' <<<"$https" >/dev/null 2>&1; then
    ready=true
    break
  fi
  sleep 1
done
[ "$ready" = true ] || fail "Hue API did not answer within ${TIMEOUT}s"
echo "Bridge config: $http"

curl -fs --max-time 5 -o /dev/null http://localhost:8080/description.xml \
  || fail "/description.xml not served"

# discovery: mDNS (_hue._tcp) and SSDP answers inside the Docker network
bridge_id=$(jq -r .bridgeid <<<"$http")
discovery=$(docker run --rm --network "$NET" -v "$CI_DIR:/ci:ro" --entrypoint python "$IMAGE" \
  /ci/discovery_check.py "$bridge_id" 2>&1) || fail "discovery check failed: $discovery"
echo "$discovery"

# light list: both fake lights and the 3 strip zones (instead of the strip) must be exported, the colour light with its
# hs values converted from HA degrees/percent (29.412, 85.098) to Hue (0-65535, 0-254)
lights=$(curl -fs --max-time 10 "http://localhost:8080/api/$USER_ID/lights") \
  || fail "light list not served"
echo "Lights: $lights"
jq -e 'type == "object" and length == 5' <<<"$lights" >/dev/null \
  || fail "expected 5 lights in: $lights"
jq -e '[.[].name] | sort == ["Test Color Lamp", "Test Lamp", "Test Strip bottom", "Test Strip middle", "Test Strip top"]' \
  <<<"$lights" >/dev/null || fail "strip zones not exported as expected: $lights"
color=$(jq -c '[.[] | select(.state.colormode == "hs")][0]' <<<"$lights")
[ -n "$color" ] && [ "$color" != "null" ] || fail "no light in colormode hs: $lights"
jq -e '.state.on == true and .state.bri == 128 and .state.hue == 5354 and .state.sat == 216' \
  <<<"$color" >/dev/null || fail "unexpected colour light state: $color"
# config is flat like on a real bridge, not nested twice (upstream #399)
jq -e '.config.archetype and (.config | has("config") | not)' <<<"$color" >/dev/null \
  || fail "light config not flat: $color"

app_log=$(docker logs ehue-app 2>&1)
ha_log=$(docker logs ehue-fakeha 2>&1)

for line in "Connected to Home Assistant" "Started HTTP webserver" "Started HTTPS webserver" \
  "Exported 5 lights" "Segment strip light.test_strip (from emulated_hue.json): 3 zones"; do
  grep -qF "$line" <<<"$app_log" || fail "missing log line: $line"
done
for bad in "Failed to create HTTP" "Cannot connect to Home Assistant" "Traceback"; do
  if grep -qF "$bad" <<<"$app_log"; then fail "error in app log: $bad"; fi
done
for cmd in subscribe_events get_states config/area_registry/list \
  config/device_registry/list config/entity_registry/list; do
  grep -qx "COMMAND $cmd" <<<"$ha_log" || fail "app did not request $cmd"
done

# control path: switch the colour light (brightness + hue/sat) and turn the
# dimmable light off through the Hue API; the fake must receive the service calls
curl -fs --max-time 5 -X PUT -d '{"on": true, "bri": 100, "hue": 10000, "sat": 200}' \
  "http://localhost:8080/api/$USER_ID/lights/$(jq -r 'to_entries[] | select(.value.state.colormode == "hs") | .key' <<<"$lights")/state" \
  >/dev/null || fail "PUT colour light state failed"
curl -fs --max-time 5 -X PUT -d '{"on": false}' \
  "http://localhost:8080/api/$USER_ID/lights/$(jq -r 'to_entries[] | select(.value.name == "Test Lamp") | .key' <<<"$lights")/state" \
  >/dev/null || fail "PUT dimmable light state failed"
on_call=""; off_call=""
for _ in $(seq 1 10); do
  ha_log=$(docker logs ehue-fakeha 2>&1)
  on_call=$(grep '^SERVICE homeassistant.turn_on ' <<<"$ha_log" | grep '"light.test_color"' | tail -1 || true)
  off_call=$(grep '^SERVICE homeassistant.turn_off ' <<<"$ha_log" | grep '"light.test"' | tail -1 || true)
  [ -n "$on_call" ] && [ -n "$off_call" ] && break
  sleep 1
done
echo "Service calls: ${on_call:-none} | ${off_call:-none}"
[ -n "$off_call" ] || fail "turn_off for light.test not received"
# Hue hue 10000/65535 -> 54 degrees, sat 200/254 -> 78 %
jq -e '.brightness == 100 and .hs_color[0] == 54 and .hs_color[1] == 78' \
  <<<"${on_call#SERVICE homeassistant.turn_on }" >/dev/null \
  || fail "unexpected turn_on for light.test_color: ${on_call:-none}"

# colour temperature: the Hue API speaks mireds, Home Assistant kelvin
# (sent after a pause: commands without a brightness change are throttled per light)
sleep 2
curl -fs --max-time 5 -X PUT -d '{"on": true, "ct": 400}' \
  "http://localhost:8080/api/$USER_ID/lights/$(jq -r 'to_entries[] | select(.value.state.colormode == "hs") | .key' <<<"$lights")/state" \
  >/dev/null || fail "PUT ct failed"
ct_call=""
for _ in $(seq 1 10); do
  ct_call=$(docker logs ehue-fakeha 2>&1 | grep '^SERVICE homeassistant.turn_on ' | grep 'color_temp_kelvin' | tail -1 || true)
  [ -n "$ct_call" ] && break
  sleep 1
done
echo "Colour temperature call: ${ct_call:-none}"
jq -e '.color_temp_kelvin == 2500 and (has("color_temp") | not)' \
  <<<"${ct_call#SERVICE homeassistant.turn_on }" >/dev/null \
  || fail "unexpected colour temperature call: ${ct_call:-none}"

# segment strip: colour the bottom zone red; the strip gets one mqtt.publish with
# segment_colors (red at the bottom, fading to black at the top), then all zones off
zone_id() { jq -r --arg n "$1" 'to_entries[] | select(.value.name == $n) | .key' <<<"$lights"; }
curl -fs --max-time 5 -X PUT -d '{"on": true, "bri": 254, "xy": [0.7, 0.29]}' \
  "http://localhost:8080/api/$USER_ID/lights/$(zone_id "Test Strip bottom")/state" \
  >/dev/null || fail "PUT strip zone failed"
strip_call=""
for _ in $(seq 1 10); do
  strip_call=$(docker logs ehue-fakeha 2>&1 | grep '^SERVICE mqtt.publish ' | grep 'segment_colors' | tail -1 || true)
  [ -n "$strip_call" ] && break
  sleep 1
done
echo "Strip call: ${strip_call:-none}"
strip_data=${strip_call#SERVICE mqtt.publish }
jq -e '.topic == "zigbee2mqtt/Test Strip/set"' <<<"$strip_data" >/dev/null \
  || fail "unexpected strip topic: ${strip_call:-none}"
jq -e '.payload | fromjson | .state == "ON" and (.segment_colors | length == 10)
  and .segment_colors[0].color.r > 200 and .segment_colors[0].color.g < 50
  and .segment_colors[9].color.r < 50' <<<"$strip_data" >/dev/null \
  || fail "unexpected strip payload: ${strip_call:-none}"
# pause: commands within the throttle time (150 ms) of a light are dropped
sleep 1
curl -fs --max-time 5 -X PUT -d '{"on": false}' \
  "http://localhost:8080/api/$USER_ID/lights/$(zone_id "Test Strip bottom")/state" \
  >/dev/null || fail "PUT strip zone off failed"
off_strip=""
for _ in $(seq 1 10); do
  off_strip=$(docker logs ehue-fakeha 2>&1 | grep '^SERVICE mqtt.publish ' | grep -F '\"state\": \"OFF\"' | tail -1 || true)
  [ -n "$off_strip" ] && break
  sleep 1
done
[ -n "$off_strip" ] || fail "strip was not switched off"
if grep -qF "Traceback" <<<"$(docker logs ehue-app 2>&1)"; then fail "error in app log after strip test"; fi

echo "Start test passed: app connected to the fake Home Assistant and serves the Hue API."

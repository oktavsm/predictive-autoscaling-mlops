import http from 'k6/http';
import { check, sleep } from 'k6';

const TARGET_URL = __ENV.TARGET_URL || 'https://api.titipin.me';
const THINK_MIN = parseFloat(__ENV.THINK_MIN || '0.2');
const THINK_MAX = parseFloat(__ENV.THINK_MAX || '0.8');
const DRIFT_PAYLOAD_BYTES = parseInt(__ENV.DRIFT_PAYLOAD_BYTES || '2048', 10);
const DRIFT_GENERATION = __ENV.DRIFT_GENERATION || '0';

export const options = {
  discardResponseBodies: true,
  thresholds: {
    http_req_failed: ['rate<0.15'],
  },
};

const USER_AGENTS = [
  'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36',
  'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15',
  'Mozilla/5.0 (Linux; Android 14; SM-S918B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.6613.88 Mobile Safari/537.36',
  'Mozilla/5.0 (iPhone; CPU iPhone OS 17_6_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1',
];

export default function () {
  const ua = USER_AGENTS[Math.floor(Math.random() * USER_AGENTS.length)];
  const endpoint = __ENV.DRIFT_MODE === '1'
    ? `${TARGET_URL}/api/v1/jastip/listings?drift_gen=${DRIFT_GENERATION}`
    : TARGET_URL;
  const res = http.get(endpoint, {
    headers: {
      'User-Agent': ua,
      'Accept': 'application/json,text/html,application/xhtml+xml;q=0.9,*/*;q=0.8',
      'Accept-Language': 'en-US,en;q=0.9,id;q=0.8',
      'X-Traffic-Source': 'cp-bcc-continuous-generator',
      'X-Traffic-Profile': __ENV.TRAFFIC_PROFILE || 'STEADY_NORMAL',
      ...(__ENV.DRIFT_MODE === '1'
        ? {
            'X-Drift-Generation': DRIFT_GENERATION,
            'X-Drift-Payload': 'x'.repeat(Math.min(16384, Math.max(512, DRIFT_PAYLOAD_BYTES))),
          }
        : {}),
    },
    timeout: '8s',
  });

  check(res, {
    'status is 2xx': (r) => r.status >= 200 && r.status < 300,
  });

  const thinkTime = Math.random() * (THINK_MAX - THINK_MIN) + THINK_MIN;
  sleep(thinkTime);
}

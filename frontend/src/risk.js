// Map an activity_score in [0,1] to a colour on the cool->hot risk ramp, and
// to a circle radius. The ramp is stretched across the score range that
// actually occurs (~0.2–0.9) so the differentiation the score computes is
// visible on the map instead of every zone looking the same red.

function lerp(a, b, t) {
  return a + (b - a) * t;
}
function hex(c) {
  return Math.round(c).toString(16).padStart(2, "0");
}
function mix(c1, c2, t) {
  return `#${hex(lerp(c1[0], c2[0], t))}${hex(lerp(c1[1], c2[1], t))}${hex(
    lerp(c1[2], c2[2], t)
  )}`;
}

const COOL = [59, 85, 107]; // --risk-cool
const MID = [217, 130, 43]; // --risk-mid
const HOT = [239, 59, 45]; // --risk-hot

export function riskColor(score) {
  const t = Math.max(0, Math.min(1, (score - 0.2) / 0.7));
  return t < 0.5 ? mix(COOL, MID, t / 0.5) : mix(MID, HOT, (t - 0.5) / 0.5);
}

// Radius in metres for a Leaflet circle: scales with score so hot zones read
// bigger, with a floor so small clusters stay clickable.
export function riskRadiusMeters(score) {
  const t = Math.max(0, Math.min(1, (score - 0.2) / 0.7));
  return 900 + t * 3200;
}

export function scoreTextColor(score) {
  // dark ink on the warm/hot end for contrast on the score chip
  return riskColor(score);
}

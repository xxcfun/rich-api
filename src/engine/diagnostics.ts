// For a single ball under independent fair draws the count has a binomial law.
// Build relative probabilities outwards from the mode to avoid factorial overflow.
export function binomial(n: number, p: number) {
  const mode = Math.floor((n + 1) * p)
  const weights = new Float64Array(n + 1)
  weights[mode] = 1
  for (let k = mode; k > 0; k--) weights[k - 1] = (weights[k] * k * (1 - p)) / ((n - k + 1) * p)
  for (let k = mode; k < n; k++) weights[k + 1] = (weights[k] * (n - k) * p) / ((k + 1) * (1 - p))
  const total = weights.reduce((a, b) => a + b)
  return weights.map((w) => w / total)
}
export function holm(values: number[]) {
  const order = values.map((p, i) => ({ p, i })).sort((a, b) => a.p - b.p)
  const adjusted: number[] = []
  let previous = 0
  order.forEach(({ p, i }, k) => {
    previous = Math.min(1, Math.max(previous, (values.length - k) * p))
    adjusted[i] = previous
  })
  return adjusted
}
export function frequencyTest(counts: number[], n: number, p: number) {
  const mass = binomial(n, p)
  const raw = counts.map((c) => {
    const deviation = Math.abs(c - n * p)
    return Math.min(
      1,
      mass.reduce((s, w, k) => (Math.abs(k - n * p) + 1e-10 >= deviation ? s + w : s), 0),
    )
  })
  const adjusted = holm(raw)
  return raw.map((v, i) => ({ id: i + 1, raw: v, adjusted: adjusted[i] })).sort((a, b) => a.raw - b.raw)
}

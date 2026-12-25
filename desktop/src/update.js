'use strict'
/** The newest installer on the server for this computer, or '' when this version is current. */
function newer(files, mine, system, arch) {
  const parts = (v) => String(v).split('.').map((n) => Number(n) || 0)
  const compare = (a, b) => { const x = parts(a), y = parts(b); for (let i = 0; i < 3; i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) - (y[i] || 0); return 0 }
  // Windows on ARM runs the x64 app.
  const mineToo = (files || []).filter((f) => f.system === system && (system === 'windows' || f.arch === arch)).map((f) => f.version).sort(compare)
  const latest = mineToo.at(-1)
  return latest && compare(latest, mine) > 0 ? latest : ''
}

module.exports = { newer }

// The recording plays, and each step appears at the moment it was done.
const live = document.getElementById('live')
if (live) {
  const video = document.getElementById('rec'), button = document.getElementById('play'), now = document.getElementById('now')
  const steps = [...live.querySelectorAll('li')], still = matchMedia('(prefers-reduced-motion: reduce)').matches
  let stopped = still
  const show = () => {
    let last
    steps.forEach((s) => { const on = video.currentTime >= +s.dataset.t; s.classList.toggle('on', on); if (on) last = s })
    steps.forEach((s) => s.classList.toggle('last', s === last))
    now.textContent = last ? last.dataset.c : 'Recording: create an invoice'
  }
  if (!still) { document.documentElement.classList.add('js'); video.addEventListener('timeupdate', show) }
  video.addEventListener('play', () => { button.textContent = 'Pause' })
  video.addEventListener('pause', () => { button.textContent = 'Play' })
  button.addEventListener('click', () => { stopped = !video.paused; stopped ? video.pause() : video.play() })
  new IntersectionObserver(([e]) => { if (!e.isIntersecting) video.pause(); else if (!stopped) video.play().catch(() => document.documentElement.classList.remove('js')) }, { threshold: .25 }).observe(video)
}
const copy = document.getElementById('copy')
copy?.addEventListener('click', async () => {
  await navigator.clipboard.writeText(document.getElementById('cmd').textContent)
  copy.textContent = 'Copied'; setTimeout(() => { copy.textContent = 'Copy' }, 2000)
})

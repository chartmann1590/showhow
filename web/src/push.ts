import { api } from './api'

export const pushSupported = () => 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window

export async function pushEnabled() {
  if (!pushSupported() || Notification.permission !== 'granted') return false
  const reg = await navigator.serviceWorker.getRegistration()
  return !!(await reg?.pushManager.getSubscription())
}

export async function enablePush() {
  if ((await Notification.requestPermission()) !== 'granted') {
    throw new Error('Notifications are blocked for this site. Allow them in your browser settings, then try again.')
  }
  const reg = await navigator.serviceWorker.ready
  const { key } = await api<{ key: string }>('/push/key')
  const raw = Uint8Array.from(atob(key.replaceAll('-', '+').replaceAll('_', '/')), (c) => c.charCodeAt(0))
  const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: raw })
  const { endpoint, keys } = sub.toJSON()
  try {
    await api('/push/subscribe', { json: { endpoint, ...keys } })
  } catch (e) {
    await sub.unsubscribe()
    throw e
  }
}

export async function disablePush() {
  const sub = await (await navigator.serviceWorker.getRegistration())?.pushManager.getSubscription()
  if (!sub) return
  await api('/push/unsubscribe', { json: { endpoint: sub.endpoint } })
  await sub.unsubscribe()
}

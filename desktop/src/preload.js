'use strict'
const { contextBridge, ipcRenderer } = require('electron')

const call = ['state', 'connect', 'cancelConnect', 'disconnect', 'sources', 'pickArea', 'record', 'pause', 'finish', 'discard', 'open', 'retry', 'forget', 'settings', 'permissions', 'openPermission', 'close', 'areaDone', 'controls', 'update', 'checkUpdate', 'link']
contextBridge.exposeInMainWorld('app', {
  ...Object.fromEntries(call.map((n) => [n, (...a) => ipcRenderer.invoke(n, ...a)])),
  mac: process.platform === 'darwin',
  on: (name, fn) => { if (['state', 'tick', 'count', 'rec-start', 'rec-cover', 'rec-pause', 'rec-stop', 'area', 'about'].includes(name)) ipcRenderer.on(name, (_e, d) => fn(d)) },
  started: () => ipcRenderer.send('rec-started'),
  alive: () => ipcRenderer.send('rec-alive'),
  chunk: (b) => ipcRenderer.send('rec-chunk', b),
  stopped: () => ipcRenderer.send('rec-stopped'),
  failed: (m) => ipcRenderer.send('rec-failed', String(m)),
})

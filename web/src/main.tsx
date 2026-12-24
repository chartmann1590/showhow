import '@fontsource-variable/onest'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router'
import { App } from './app'
import './styles.css'
import { Toasts } from './ui'

createRoot(document.getElementById('root')!).render(<BrowserRouter><Toasts><App /></Toasts></BrowserRouter>)

if ('serviceWorker' in navigator && import.meta.env.PROD) navigator.serviceWorker.register('/sw.js').catch(() => {})

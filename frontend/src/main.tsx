import { createRoot } from 'react-dom/client'
import '@fontsource-variable/inter/index.css'
import './style.css'
import './history.css'
import './controls.css'
import './reports.css'
import App from './App'

createRoot(document.getElementById('root')!).render(<App />)

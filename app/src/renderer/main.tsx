import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from './App'
import { savedTheme, setTheme } from './theme'
import '@fontsource-variable/archivo'
import './styles.css'

void setTheme(savedTheme())

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>
)

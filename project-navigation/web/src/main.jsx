import React from 'react'
import { createRoot } from 'react-dom/client'
import '@xyflow/react/dist/style.css'
import './styles.css'
import App from './App.jsx'

const boot = document.getElementById('boot')
if (boot) boot.remove()
createRoot(document.getElementById('root')).render(<App />)

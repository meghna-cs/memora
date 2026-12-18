import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import { Site } from './Site';
import './style.css';
import './public.css';

createRoot(document.getElementById('root')!).render(<StrictMode><BrowserRouter><Site /></BrowserRouter></StrictMode>);

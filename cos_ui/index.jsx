import { createRoot } from 'react-dom/client';
import './design/base.css';
import './apps/index.js';
import { Shell } from './shell/shell.jsx';

createRoot(document.getElementById('cos-root')).render(<Shell />);

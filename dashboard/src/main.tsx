import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import './styles.css';
import './rooms.css';
import Receiver from './components/Receiver';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    {document.querySelector('meta[name=csi-receiver]') ? <Receiver /> : <App />}
  </StrictMode>,
);

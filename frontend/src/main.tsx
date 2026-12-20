import '@freemocap/ui/styles.css';
import './styles/skellyclicker.css';
import {StrictMode} from 'react';
import {createRoot} from 'react-dom/client';
import {I18nextProvider} from 'react-i18next';
import {Provider} from 'react-redux';
import {BrowserRouter} from 'react-router-dom';
import {AppShell} from './app/AppShell';
import {LiveProvider} from './app/LiveContext';
import {store} from './app/store';
import i18n from './i18n';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <Provider store={store}>
      <I18nextProvider i18n={i18n}>
        <LiveProvider>
          <BrowserRouter>
            <AppShell />
          </BrowserRouter>
        </LiveProvider>
      </I18nextProvider>
    </Provider>
  </StrictMode>,
);

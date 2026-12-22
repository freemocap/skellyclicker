import {createInstance} from 'i18next';
import {initReactI18next} from 'react-i18next';
import en from './en.json';

/** English only for now; every UI string goes through t() so translation can come later (10). */
const i18n = createInstance();
void i18n.use(initReactI18next).init({
  lng: 'en',
  fallbackLng: 'en',
  initAsync: false,
  resources: {en: {translation: en}},
  interpolation: {escapeValue: false},
});

export default i18n;

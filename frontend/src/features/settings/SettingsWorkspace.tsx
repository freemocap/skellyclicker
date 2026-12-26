/** User settings (01 §User settings): the author name, keyboard shortcuts (04) and the debug
 * report (03 §Meta). */
import {ButtonSm} from '@freemocap/ui';
import {useEffect, useState, type FormEvent} from 'react';
import {useTranslation} from 'react-i18next';
import {useLocation} from 'react-router-dom';
import {apiErrorMessage, useGetUserSettingsQuery, usePutUserSettingsMutation} from '../../api/api';
import {KeybindingsEditor} from '../keys/KeybindingsEditor';
import {DebugReportCard} from './DebugReportCard';
import {Field} from '../../components/Field';

export function SettingsWorkspace() {
  const {t} = useTranslation();
  const settings = useGetUserSettingsQuery();
  const [save, saving] = usePutUserSettingsMutation();
  const [author, setAuthor] = useState('');
  useEffect(() => setAuthor(settings.data?.author ?? ''), [settings.data?.author]);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!settings.data) return;
    void save({userSettings: {...settings.data, author: author.trim() || null}});
  };
  const error = apiErrorMessage(saving.error);
  // `/settings#shortcuts` (from the help overlay) scrolls to the shortcuts.
  const {hash} = useLocation();
  useEffect(() => {
    if (hash && settings.data) document.getElementById(hash.slice(1))?.scrollIntoView();
  }, [hash, settings.data]);

  return (
    <section className="sc-page">
      <h2 className="sc-title">{t('settings.title')}</h2>
      <form className="sc-card" onSubmit={submit}>
        <div className="sc-settings">
          <Field label={t('settings.author')} info={t('settings.authorHelp')}>
            <input className="setting-text-input" value={author} onChange={(e) => setAuthor(e.target.value)} autoComplete="name" />
          </Field>
        </div>
        <div className="sc-dialog-footer">
          {saving.isSuccess && <span className="sc-muted">{t('settings.saved')}</span>}
          <ButtonSm text={t('settings.save')} className="primary accent" disabled={saving.isLoading} />
        </div>
        {error && <p className="sc-notice sc-notice-danger" role="alert">{t('errors.generic', {message: error})}</p>}
      </form>
      <KeybindingsEditor />
      <DebugReportCard />
    </section>
  );
}

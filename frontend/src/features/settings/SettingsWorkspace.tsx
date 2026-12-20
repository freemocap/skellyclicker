/** User settings (01 §User settings). M0: the author name; keybindings/display come with 04. */
import {ButtonSm} from '@freemocap/ui';
import {useEffect, useState, type FormEvent} from 'react';
import {useTranslation} from 'react-i18next';
import {apiErrorMessage, useGetUserSettingsQuery, usePutUserSettingsMutation} from '../../api/api';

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

  return (
    <section className="sc-page">
      <h2 className="sc-title">{t('settings.title')}</h2>
      <form className="sc-card" onSubmit={submit}>
        <label className="sc-field">
          <span>{t('settings.author')}</span>
          <input value={author} onChange={(e) => setAuthor(e.target.value)} autoComplete="name" />
        </label>
        <p className="sc-help">{t('settings.authorHelp')}</p>
        <div className="sc-row">
          <ButtonSm text={t('settings.save')} buttonType="accent-outline" disabled={saving.isLoading} />
          {saving.isSuccess && <span className="sc-muted">{t('settings.saved')}</span>}
        </div>
        {error && <p className="sc-notice sc-notice-danger" role="alert">{t('errors.generic', {message: error})}</p>}
      </form>
    </section>
  );
}

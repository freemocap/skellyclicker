/** Debug report (03 §Meta): fetch `GET /api/debug` and copy it, to paste into a bug report. */
import {ButtonSm} from '@freemocap/ui';
import {useState} from 'react';
import {useTranslation} from 'react-i18next';
import {api, apiErrorMessage} from '../../api/api';

export function DebugReportCard() {
  const {t} = useTranslation();
  const [fetchReport, report] = api.endpoints.getDebugReport.useLazyQuery();
  const [text, setText] = useState<string | null>(null);
  const [copied, setCopied] = useState<boolean | null>(null);

  const copy = async () => {
    setCopied(null);
    // Always a fresh report: it describes the backend at this moment.
    const result = await fetchReport(undefined, false);
    if (!result.data) return;
    const json = JSON.stringify(result.data, null, 2);
    setText(json);
    // Clipboard access can be refused; the report is then shown below to copy by hand.
    setCopied(await navigator.clipboard.writeText(json).then(() => true, () => false));
  };
  const error = apiErrorMessage(report.error);

  return (
    <section className="sc-card" aria-labelledby="sc-debug-report">
      <h3 id="sc-debug-report" className="sc-subtitle">{t('settings.debug.title')}</h3>
      <p className="sc-help">{t('settings.debug.help')}</p>
      <div className="sc-row">
        <ButtonSm
          text={report.isFetching ? t('settings.debug.gathering') : t('settings.debug.copy')}
          buttonType="accent-outline"
          disabled={report.isFetching}
          onClick={() => void copy()}
        />
        {copied === true && <span className="sc-muted">{t('settings.debug.copied')}</span>}
        {copied === false && <span className="sc-muted">{t('settings.debug.copyFailed')}</span>}
      </div>
      {error && <p className="sc-notice sc-notice-danger" role="alert">{t('errors.generic', {message: error})}</p>}
      {text && (
        <details open={copied === false}>
          <summary>{t('settings.debug.show')}</summary>
          <pre className="sc-log">{text}</pre>
        </details>
      )}
    </section>
  );
}

/** Help overlay (`h`): every action and its current keys, from the registry. Not a modal, so
 * the shortcuts (including `h` and `Esc` to close it) keep working while it is open. */
import {useTranslation} from 'react-i18next';
import {Link} from 'react-router-dom';
import {ACTIONS, CATEGORIES} from './actions';
import {formatChord} from './chords';
import {useBindings, useLayoutMap} from './useShortcuts';

export function ShortcutHelp({onClose}: {onClose: () => void}) {
  const {t} = useTranslation();
  const bindings = useBindings();
  const layout = useLayoutMap();
  return (
    <aside className="sc-help-overlay" aria-label={t('keys.helpTitle')}>
      <header className="sc-row">
        <strong className="text-white">{t('keys.helpTitle')}</strong>
        <span className="sc-spacer" />
        <Link className="sc-link" to="/settings#shortcuts">{t('keys.change')}</Link>
        <button type="button" className="sc-link" onClick={onClose} aria-label={t('keys.close')}>×</button>
      </header>
      <div className="sc-help-columns">
        {CATEGORIES.map((category) => (
          <section key={category}>
            <h3>{t(`keys.categories.${category}`)}</h3>
            <dl>
              {ACTIONS.filter((a) => a.category === category).map((a) => (
                <div key={a.id} className="sc-help-row">
                  <dt>{t(`keys.actions.${a.id}`)}</dt>
                  <dd>
                    {(bindings.get(a.id) ?? []).length === 0 ? (
                      <span className="sc-muted">{t('keys.unbound')}</span>
                    ) : (
                      bindings.get(a.id)!.map((c) => <kbd key={c}>{formatChord(c, undefined, layout)}</kbd>)
                    )}
                  </dd>
                </div>
              ))}
            </dl>
          </section>
        ))}
        <section>
          <h3>{t('keys.categories.mouse')}</h3>
          <dl>
            {(['place', 'drag', 'clear', 'zoom', 'pan'] as const).map((m) => (
              <div key={m} className="sc-help-row">
                <dt>{t(`keys.mouse.${m}.what`)}</dt>
                <dd><kbd>{t(`keys.mouse.${m}.how`)}</kbd></dd>
              </div>
            ))}
          </dl>
        </section>
      </div>
    </aside>
  );
}

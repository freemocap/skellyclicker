/** "Who's labeling?" (01 §Author). Asked once, pre-filled with the OS login name; the header's
 * author button reopens it. Changing the author starts a new labeling session. */
import {PipelineDialog} from '@freemocap/ui';
import {useEffect, useState} from 'react';
import {createPortal} from 'react-dom';
import {useTranslation} from 'react-i18next';
import {
  useGetAuthorSuggestionQuery,
  useGetUserSettingsQuery,
  usePatchUserStateMutation,
  usePutUserSettingsMutation,
} from '../../api/api';
import {SubmitButton} from '../../components/SubmitButton';
import {Button} from '../../components/Button';
import {Field} from '../../components/Field';

export function AuthorPrompt({onClose}: {onClose: () => void}) {
  const {t} = useTranslation();
  const settings = useGetUserSettingsQuery();
  const suggestion = useGetAuthorSuggestionQuery(undefined, {skip: !!settings.data?.author});
  const [putSettings] = usePutUserSettingsMutation();
  const [patchState] = usePatchUserStateMutation();
  const [name, setName] = useState<string | null>(null);
  useEffect(() => {
    if (name === null && settings.data) {
      const initial = settings.data.author ?? suggestion.data?.author;
      if (initial !== undefined || suggestion.isSuccess || suggestion.isError) setName(initial ?? '');
    }
  }, [name, settings.data, suggestion.data, suggestion.isSuccess, suggestion.isError]);

  const close = () => {
    void patchState({body: {author_asked: true}});
    onClose();
  };
  const save = async () => {
    if (!settings.data) return;
    await putSettings({userSettings: {...settings.data, author: (name ?? '').trim() || null}});
    close();
  };

  return createPortal(
    <PipelineDialog title={t('author.title')} onClose={close}>
      <form
        className="sc-dialog-body sc-author"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <div className="sc-settings">
          <Field label={t('author.name')} info={t('author.help')}>
            <input className="setting-text-input" autoFocus value={name ?? ''} onChange={(e) => setName(e.target.value)} autoComplete="name" />
          </Field>
        </div>
        <div className="sc-dialog-footer">
          <Button onClick={close}>
            {t('author.skip')}
          </Button>
          <SubmitButton text={t('author.save')} disabledReason={(name ?? '').trim() ? null : t('author.needName')} />
        </div>
      </form>
    </PipelineDialog>,
    document.body,
  );
}

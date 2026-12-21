/** The SDK dialog, portalled to the body (opened from inside scrolling panels). */
import {PipelineDialog} from '@freemocap/ui';
import type {ReactNode} from 'react';
import {createPortal} from 'react-dom';

export function Dialog({title, subtitle, onClose, children}: {title: string; subtitle?: string; onClose: () => void; children: ReactNode}) {
  return createPortal(
    <PipelineDialog title={title} subtitle={subtitle} onClose={onClose}>
      {children}
    </PipelineDialog>,
    document.body,
  );
}

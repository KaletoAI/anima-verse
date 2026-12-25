import { useEffect, useRef, useState } from 'react';
import { apiGet, Modal, thumbUrl, thumbWidth, useEnlarge, useI18n, useToast } from '@anima/player-ui';
import { uiActions } from './bus';

const PREVIEW_W = thumbWidth(384);

interface RoomItemDetail {
  item_id: string;
  name: string;
  description: string;
  image_url: string | null;
  quantity: number;
}

/** Portaled HUD modal showing an item lying visibly in the avatar's room. */
export function ItemLookModal({
  itemId,
  onClose,
}: {
  itemId: string;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const { toast } = useToast();
  const [item, setItem] = useState<RoomItemDetail | null>(null);
  const lightboxClose = useRef<(() => void) | null>(null);
  const enlarge = useEnlarge((dispose) => {
    lightboxClose.current?.();
    lightboxClose.current = dispose;
  });
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  const toastRef = useRef(toast);
  toastRef.current = toast;

  useEffect(() => {
    let alive = true;
    setItem(null);
    apiGet<RoomItemDetail>(`/play/room-item/${encodeURIComponent(itemId)}`)
      .then((data) => {
        if (alive) setItem(data);
      })
      .catch((err: unknown) => {
        if (!alive) return;
        const msg = err instanceof Error ? err.message : String(err);
        if (uiActions.toast) uiActions.toast(msg);
        else toastRef.current(msg, 'error');
        closeRef.current();
      });
    return () => {
      alive = false;
    };
  }, [itemId]);

  useEffect(() => () => {
    lightboxClose.current?.();
    lightboxClose.current = null;
  }, []);

  return (
    <Modal title={item ? item.name : t('Loading…')} onClose={onClose} className="item-look-modal"
      bodyClassName="item-look-body"
      footer={
        <>
          <button type="button" className="ga-btn" onClick={onClose}>
            {t('Close')}
          </button>
        </>
      }>
      {!item ? (
        <div className="ga-loading">{t('Loading…')}</div>
      ) : (
        <>
          {item.image_url && (
            <img
              className="item-look-image"
              src={thumbUrl(item.image_url, PREVIEW_W)}
              alt={item.name}
              {...enlarge({ src: item.image_url, alt: item.name })}
            />
          )}
          {item.quantity > 1 && (
            <div className="item-look-qty">
              {t('Quantity: {n}').replace('{n}', String(item.quantity))}
            </div>
          )}
          {item.description && (
            <div className="item-look-desc">{item.description}</div>
          )}
        </>
      )}
    </Modal>
  );
}

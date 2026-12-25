/** A picture enlarged over the page, on white (the cut textures and drawings have transparent parts). */
import type { ReactNode } from 'react'
import { Modal } from '@anima/player-ui'

export function PictureModal({ label, onClose, children }: {
  label: string
  onClose: () => void
  /** The picture: an `<img>` or a drawing. */
  children: ReactNode
}) {
  return (
    <Modal title={label} onClose={onClose} className="ga-picture-modal">
      <div className="ga-picture-modal-sheet" onClick={onClose}>{children}</div>
    </Modal>
  )
}

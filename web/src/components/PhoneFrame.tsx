import type { ReactNode } from 'react'

interface Props {
  children: ReactNode
}

export function PhoneFrame({ children }: Props) {
  return (
    <div className="page-shell">
      <div className="phone-frame">
        <div className="phone-screen">
          <div className="phone-statusbar" aria-hidden="true">
            <span>18:41</span>
            <span className="phone-camera" />
            <span className="phone-status-icons">
              <span>5G</span>
              <span>100%</span>
            </span>
          </div>
          {children}
        </div>
      </div>
    </div>
  )
}

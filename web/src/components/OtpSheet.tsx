// Нижняя шторка подтверждения по SMS и имитация банковского push-уведомления (задача F-14).
import {
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type ClipboardEvent,
  type KeyboardEvent,
} from 'react'
import type { OtpChallenge, PaymentDraft } from '../types'
import { formatMoney } from '../utils/format'
import './OtpSheet.css'

const OTP_LENGTH = 6
const PUSH_TIMEOUT_MS = 5000

export interface PendingOtp {
  messageId: string
  draft: PaymentDraft
  challenge: OtpChallenge
  errorText: string | null
  errorSeq: number
  pushSeq: number
}

interface Props {
  pendingOtp: PendingOtp | null
  busy: boolean
  onSubmitCode: (code: string) => void
  onResend: () => void
  onCancel: () => void
}

function emptyDigits(): string[] {
  return Array.from({ length: OTP_LENGTH }, () => '')
}

function formatCountdown(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(totalSeconds))
  const minutes = Math.floor(safe / 60)
  const seconds = safe % 60
  return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`
}

export function OtpSheet({ pendingOtp, busy, onSubmitCode, onResend, onCancel }: Props) {
  if (!pendingOtp) return null

  return (
    <OtpSheetContent
      key={`${pendingOtp.messageId}:${pendingOtp.challenge.draft_id}`}
      pendingOtp={pendingOtp}
      busy={busy}
      onSubmitCode={onSubmitCode}
      onResend={onResend}
      onCancel={onCancel}
    />
  )
}

interface ContentProps {
  pendingOtp: PendingOtp
  busy: boolean
  onSubmitCode: (code: string) => void
  onResend: () => void
  onCancel: () => void
}

function OtpSheetContent({
  pendingOtp,
  busy,
  onSubmitCode,
  onResend,
  onCancel,
}: ContentProps) {
  const { draft, challenge, errorText, errorSeq, pushSeq } = pendingOtp
  const demoCode = challenge.demo_code

  const [digits, setDigits] = useState<string[]>(emptyDigits)
  const [pushVisible, setPushVisible] = useState<boolean>(Boolean(demoCode))
  const [secondsLeft, setSecondsLeft] = useState<number>(() =>
    Math.max(0, Math.floor(challenge.expires_in)),
  )

  const inputRefs = useRef<(HTMLInputElement | null)[]>([])
  const submittedKeyRef = useRef<string | null>(null)
  const shouldFocusFirstRef = useRef<boolean>(true)

  useEffect(() => {
    if (!demoCode) {
      setPushVisible(false)
      return
    }
    setPushVisible(true)
    const timerId = window.setTimeout(() => {
      setPushVisible(false)
    }, PUSH_TIMEOUT_MS)
    return () => {
      window.clearTimeout(timerId)
    }
  }, [pushSeq, demoCode])

  useEffect(() => {
    setDigits(emptyDigits())
    submittedKeyRef.current = null
    shouldFocusFirstRef.current = true
  }, [errorSeq, pushSeq])

  useEffect(() => {
    if (!busy && shouldFocusFirstRef.current) {
      shouldFocusFirstRef.current = false
      inputRefs.current[0]?.focus()
    }
  }, [errorSeq, pushSeq, busy])

  useEffect(() => {
    const start = Math.max(0, Math.floor(challenge.expires_in))
    setSecondsLeft(start)
    if (start <= 0) return

    const intervalId = window.setInterval(() => {
      setSecondsLeft((prev) => {
        if (prev <= 1) {
          window.clearInterval(intervalId)
          return 0
        }
        return prev - 1
      })
    }, 1000)

    return () => {
      window.clearInterval(intervalId)
    }
  }, [pushSeq, challenge.expires_in])

  function submitCode(code: string) {
    if (busy || code.length !== OTP_LENGTH) return
    const attemptKey = `${pushSeq}:${errorSeq}:${code}`
    if (submittedKeyRef.current === attemptKey) return
    submittedKeyRef.current = attemptKey
    onSubmitCode(code)
  }

  function applySingleDigit(index: number, digit: string) {
    const next = [...digits]
    next[index] = digit
    setDigits(next)

    if (index < OTP_LENGTH - 1) {
      inputRefs.current[index + 1]?.focus()
    }

    if (next.every((cell) => cell.length === 1)) {
      submitCode(next.join(''))
    } else {
      submittedKeyRef.current = null
    }
  }

  function handleChange(index: number, event: ChangeEvent<HTMLInputElement>) {
    if (busy) return
    const raw = event.target.value.replace(/\D/g, '')

    if (raw.length === 0) {
      if (digits[index] !== '') {
        const next = [...digits]
        next[index] = ''
        setDigits(next)
        submittedKeyRef.current = null
      }
      return
    }

    if (raw.length === 1) {
      applySingleDigit(index, raw)
      return
    }

    const next = [...digits]
    const startIndex = raw.length >= OTP_LENGTH ? 0 : index
    const slice = raw.slice(0, OTP_LENGTH - startIndex)
    for (let i = 0; i < slice.length; i += 1) {
      next[startIndex + i] = slice[i]
    }
    setDigits(next)

    const nextFocus = Math.min(startIndex + slice.length, OTP_LENGTH - 1)
    inputRefs.current[nextFocus]?.focus()

    if (next.every((cell) => cell.length === 1)) {
      submitCode(next.join(''))
    } else {
      submittedKeyRef.current = null
    }
  }

  function handleKeyDown(index: number, event: KeyboardEvent<HTMLInputElement>) {
    if (busy) return

    if (event.key === 'Backspace') {
      event.preventDefault()
      if (digits[index] !== '') {
        const next = [...digits]
        next[index] = ''
        setDigits(next)
        submittedKeyRef.current = null
      } else if (index > 0) {
        const next = [...digits]
        next[index - 1] = ''
        setDigits(next)
        submittedKeyRef.current = null
        inputRefs.current[index - 1]?.focus()
      }
      return
    }

    if (event.key === 'ArrowLeft' && index > 0) {
      event.preventDefault()
      inputRefs.current[index - 1]?.focus()
      return
    }

    if (event.key === 'ArrowRight' && index < OTP_LENGTH - 1) {
      event.preventDefault()
      inputRefs.current[index + 1]?.focus()
      return
    }

    if (
      /^[0-9]$/.test(event.key) &&
      !event.ctrlKey &&
      !event.metaKey &&
      !event.altKey &&
      digits[index] !== ''
    ) {
      event.preventDefault()
      applySingleDigit(index, event.key)
    }
  }

  function handlePaste(event: ClipboardEvent<HTMLInputElement>) {
    event.preventDefault()
    if (busy) return

    const pasted = event.clipboardData.getData('text').replace(/\D/g, '').slice(0, OTP_LENGTH)
    if (!pasted) return

    const next = Array.from({ length: OTP_LENGTH }, (_, i) => pasted[i] ?? '')
    setDigits(next)

    if (pasted.length === OTP_LENGTH) {
      inputRefs.current[OTP_LENGTH - 1]?.focus()
      submitCode(pasted)
    } else {
      submittedKeyRef.current = null
      inputRefs.current[Math.min(pasted.length, OTP_LENGTH - 1)]?.focus()
    }
  }

  const hasError = errorSeq > 0 && Boolean(errorText)
  const isExpired = secondsLeft === 0
  const isLowAttempts = challenge.attempts_left <= 1

  return (
    <>
      {demoCode && pushVisible && (
        <div
          key={pushSeq}
          className="otp-push"
          role="status"
          aria-live="polite"
        >
          <div className="otp-push-badge" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="20" height="20" fill="none">
              <circle cx="12" cy="12" r="9" stroke="currentColor" strokeWidth="2.1" />
              <path
                d="M8.4 12.2l2.4 2.4 5-5.2"
                stroke="currentColor"
                strokeWidth="2.2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </div>
          <div className="otp-push-content">
            <div className="otp-push-title">СберБизнес · сейчас</div>
            <div className="otp-push-body">
              Код {demoCode} для подтверждения платежа {formatMoney(draft.amount)}{' '}
              {draft.currency}. Никому его не сообщайте.
            </div>
          </div>
        </div>
      )}

      <div className="otp-sheet-backdrop">
        <div
          className="otp-sheet-panel"
          role="dialog"
          aria-modal="true"
          aria-labelledby="otp-sheet-title"
        >
          <div className="otp-sheet-header">
            <div className="otp-sheet-handle" aria-hidden="true" />
            <h2 id="otp-sheet-title" className="otp-sheet-title">
              Подтверждение по SMS
            </h2>
            <p className="otp-sheet-subtitle">Код отправлен на {challenge.phone_masked}</p>
          </div>

          <div className="otp-sheet-body">
            <div
              key={errorSeq}
              className={`otp-boxes${hasError ? ' otp-boxes--error' : ''}`}
            >
              {digits.map((digit, index) => (
                <input
                  key={index}
                  ref={(el) => {
                    inputRefs.current[index] = el
                  }}
                  type="text"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  maxLength={1}
                  aria-label={`Цифра ${index + 1} из ${OTP_LENGTH}`}
                  className={`otp-box${digit ? ' otp-box--filled' : ''}`}
                  value={digit}
                  disabled={busy}
                  onChange={(event) => handleChange(index, event)}
                  onKeyDown={(event) => handleKeyDown(index, event)}
                  onPaste={handlePaste}
                  onFocus={(event) => event.currentTarget.select()}
                />
              ))}
            </div>

            {hasError && (
              <div className="otp-error" role="alert">
                {errorText}
              </div>
            )}

            {busy && !hasError && (
              <div className="otp-status" aria-live="polite">
                Проверяем код…
              </div>
            )}

            <div className="otp-meta">
              <span className={`otp-timer${isExpired ? ' otp-timer--expired' : ''}`}>
                {isExpired ? 'Код истёк' : formatCountdown(secondsLeft)}
              </span>
              <span className={`otp-attempts${isLowAttempts ? ' otp-attempts--low' : ''}`}>
                Осталось попыток: {challenge.attempts_left}
              </span>
            </div>
          </div>

          <div className="otp-sheet-footer">
            <button
              type="button"
              className="otp-btn-resend"
              disabled={busy}
              onClick={onResend}
            >
              Отправить код ещё раз
            </button>
            <button
              type="button"
              className="otp-btn-cancel"
              disabled={busy}
              onClick={onCancel}
            >
              Отмена
            </button>
          </div>
        </div>
      </div>
    </>
  )
}

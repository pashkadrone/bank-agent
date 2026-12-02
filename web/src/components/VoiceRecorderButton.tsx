// Кнопка голосового ввода в чате AI-помощника (задача F-13).
import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import './VoiceRecorderButton.css'

const MAX_DURATION_SECONDS = 60

type RecorderState = 'idle' | 'recording' | 'transcribing'

interface Props {
  disabled: boolean
  onTranscribed: (text: string) => void
  onStatusChange: (status: string | null, error: string | null) => void
}

function formatDuration(seconds: number): string {
  const mins = Math.floor(seconds / 60)
  const secs = seconds % 60
  return `${mins}:${String(secs).padStart(2, '0')}`
}

function pickAudioFormat(): { mimeType: string; extension: 'webm' | 'ogg' } {
  if (typeof MediaRecorder !== 'undefined' && typeof MediaRecorder.isTypeSupported === 'function') {
    const candidates: Array<{ mimeType: string; extension: 'webm' | 'ogg' }> = [
      { mimeType: 'audio/webm;codecs=opus', extension: 'webm' },
      { mimeType: 'audio/webm', extension: 'webm' },
      { mimeType: 'audio/ogg;codecs=opus', extension: 'ogg' },
    ]
    for (const candidate of candidates) {
      if (MediaRecorder.isTypeSupported(candidate.mimeType)) {
        return candidate
      }
    }
  }
  return { mimeType: '', extension: 'webm' }
}

export function VoiceRecorderButton({ disabled, onTranscribed, onStatusChange }: Props) {
  const [state, setState] = useState<RecorderState>('idle')
  const [elapsedSeconds, setElapsedSeconds] = useState(0)

  const mediaRecorderRef = useRef<MediaRecorder | null>(null)
  const streamRef = useRef<MediaStream | null>(null)
  const chunksRef = useRef<Blob[]>([])
  const timerRef = useRef<number | null>(null)
  const startingRef = useRef(false)
  const unmountedRef = useRef(false)

  const onTranscribedRef = useRef(onTranscribed)
  const onStatusChangeRef = useRef(onStatusChange)

  useEffect(() => {
    onTranscribedRef.current = onTranscribed
  }, [onTranscribed])

  useEffect(() => {
    onStatusChangeRef.current = onStatusChange
  }, [onStatusChange])

  function clearTimer() {
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current)
      timerRef.current = null
    }
  }

  function stopTracks() {
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((track) => track.stop())
      streamRef.current = null
    }
  }

  function stopRecording() {
    clearTimer()
    const recorder = mediaRecorderRef.current
    if (recorder && recorder.state !== 'inactive') {
      recorder.stop()
    }
    stopTracks()
  }

  useEffect(() => {
    unmountedRef.current = false
    return () => {
      unmountedRef.current = true
      if (timerRef.current !== null) {
        window.clearInterval(timerRef.current)
        timerRef.current = null
      }
      const recorder = mediaRecorderRef.current
      if (recorder) {
        recorder.ondataavailable = null
        recorder.onstop = null
        recorder.onerror = null
        if (recorder.state !== 'inactive') {
          recorder.stop()
        }
        mediaRecorderRef.current = null
      }
      if (streamRef.current) {
        streamRef.current.getTracks().forEach((track) => track.stop())
        streamRef.current = null
      }
      chunksRef.current = []
    }
  }, [])

  async function startRecording() {
    if (disabled || state !== 'idle' || startingRef.current) return

    if (
      typeof navigator === 'undefined' ||
      !navigator.mediaDevices?.getUserMedia ||
      typeof MediaRecorder === 'undefined'
    ) {
      onStatusChangeRef.current(null, 'Ваш браузер не поддерживает запись голоса.')
      return
    }

    startingRef.current = true
    onStatusChangeRef.current('Запрашиваю доступ к микрофону…', null)

    let stream: MediaStream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch (err) {
      startingRef.current = false
      if (unmountedRef.current) return

      const errName = err instanceof DOMException || err instanceof Error ? err.name : ''
      if (errName === 'NotAllowedError' || errName === 'PermissionDeniedError') {
        onStatusChangeRef.current(
          null,
          'Нет доступа к микрофону. Разрешите доступ в настройках браузера.',
        )
      } else if (errName === 'NotFoundError') {
        onStatusChangeRef.current(null, 'Микрофон не найден на этом устройстве.')
      } else {
        onStatusChangeRef.current(null, 'Не удалось начать запись с микрофона.')
      }
      return
    }

    if (unmountedRef.current) {
      stream.getTracks().forEach((track) => track.stop())
      startingRef.current = false
      return
    }

    streamRef.current = stream
    const { mimeType, extension } = pickAudioFormat()
    const filename = `voice.${extension}`

    let recorder: MediaRecorder
    try {
      recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream)
    } catch {
      stopTracks()
      startingRef.current = false
      onStatusChangeRef.current(null, 'Не удалось начать запись с микрофона.')
      return
    }

    chunksRef.current = []
    mediaRecorderRef.current = recorder

    recorder.ondataavailable = (event: BlobEvent) => {
      if (event.data && event.data.size > 0) {
        chunksRef.current.push(event.data)
      }
    }

    recorder.onerror = () => {
      recorder.onstop = null
      clearTimer()
      stopTracks()
      mediaRecorderRef.current = null
      chunksRef.current = []
      if (!unmountedRef.current) {
        setState('idle')
        setElapsedSeconds(0)
        onStatusChangeRef.current(null, 'Не удалось начать запись с микрофона.')
      }
    }

    async function handleRecorderStop() {
      clearTimer()
      stopTracks()
      mediaRecorderRef.current = null
      if (unmountedRef.current) return

      const recordedChunks = chunksRef.current
      chunksRef.current = []
      const blob = new Blob(recordedChunks, {
        type: mimeType || recorder.mimeType || 'audio/webm',
      })

      if (blob.size === 0) {
        setState('idle')
        setElapsedSeconds(0)
        onStatusChangeRef.current(null, 'Запись пуста. Попробуйте сказать чуть дольше.')
        return
      }

      setState('transcribing')
      setElapsedSeconds(0)
      onStatusChangeRef.current('Распознаю…', null)

      try {
        const res = await api.transcribe(blob, filename)
        if (unmountedRef.current) return
        const text = res.text.trim()
        if (text) {
          onStatusChangeRef.current(null, null)
          onTranscribedRef.current(text)
        } else {
          onStatusChangeRef.current(
            null,
            'Речь не распознана. Попробуйте сказать чуть громче.',
          )
        }
      } catch (err) {
        if (unmountedRef.current) return
        const message =
          err instanceof Error && err.message
            ? err.message
            : 'Распознавание временно недоступно.'
        onStatusChangeRef.current(null, message)
      } finally {
        if (!unmountedRef.current) {
          setState('idle')
        }
      }
    }

    recorder.onstop = () => {
      void handleRecorderStop()
    }

    try {
      recorder.start()
    } catch {
      mediaRecorderRef.current = null
      stopTracks()
      startingRef.current = false
      onStatusChangeRef.current(null, 'Не удалось начать запись с микрофона.')
      return
    }

    startingRef.current = false
    setState('recording')
    setElapsedSeconds(0)
    onStatusChangeRef.current(`Запись… ${formatDuration(0)}`, null)

    let seconds = 0
    timerRef.current = window.setInterval(() => {
      seconds += 1
      if (unmountedRef.current) {
        clearTimer()
        return
      }
      setElapsedSeconds(seconds)
      onStatusChangeRef.current(`Запись… ${formatDuration(seconds)}`, null)
      if (seconds >= MAX_DURATION_SECONDS) {
        stopRecording()
      }
    }, 1000)
  }

  function handleClick() {
    if (state === 'recording') {
      stopRecording()
    } else if (state === 'idle') {
      void startRecording()
    }
  }

  const isRecording = state === 'recording'
  const isTranscribing = state === 'transcribing'
  const isButtonDisabled = isTranscribing || (disabled && !isRecording)
  const ariaLabel = isRecording
    ? 'Остановить запись'
    : isTranscribing
      ? 'Распознавание речи'
      : 'Голосовой ввод'

  const className = [
    'voice-btn',
    isRecording ? 'voice-btn--recording' : '',
    isTranscribing ? 'voice-btn--transcribing' : '',
  ]
    .filter(Boolean)
    .join(' ')

  return (
    <button
      type="button"
      className={className}
      onClick={handleClick}
      disabled={isButtonDisabled}
      aria-label={ariaLabel}
      aria-pressed={isRecording}
      aria-busy={isTranscribing}
      title={ariaLabel}
    >
      {isRecording ? (
        <>
          <span className="voice-btn-stop" aria-hidden="true" />
          <span className="voice-btn-timer">{formatDuration(elapsedSeconds)}</span>
        </>
      ) : isTranscribing ? (
        <span className="voice-btn-spinner" aria-hidden="true" />
      ) : (
        <span className="voice-btn-icon" aria-hidden="true">
          <svg
            viewBox="0 0 24 24"
            width="18"
            height="18"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <rect x="9" y="3" width="6" height="11" rx="3" />
            <path d="M5 11a7 7 0 0 0 14 0" />
            <path d="M12 18v3" />
            <path d="M9 21h6" />
          </svg>
        </span>
      )}
    </button>
  )
}

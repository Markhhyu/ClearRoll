import { Component, type ErrorInfo, type ReactNode } from 'react';
import { tz } from '../i18n';
import { platform } from '../platform';
import { recordRuntimeError } from '../state/telemetry';

interface Props {
  children: ReactNode;
}

interface State {
  error: Error | null;
}

export class ErrorBoundary extends Component<Props, State> {
  override state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  override componentDidCatch(error: Error, info: ErrorInfo): void {
    const stack = (info.componentStack ?? '').trim().split('\n').slice(0, 6).join(' | ');
    const summary = `${error.name || 'Error'}: ${error.message || String(error)}${stack ? ` (${stack})` : ''}`;
    recordRuntimeError('pageerror', summary);
    platform().log('error', `ui: unhandled render error: ${summary}`);
  }

  override render(): ReactNode {
    if (!this.state.error) return this.props.children;
    return (
      <div
        role="alert"
        style={{
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          height: '100vh',
          padding: 24,
          gap: 12,
          background: 'var(--bg-0, #1f1f1f)',
          color: 'var(--fg-0, #e8e8e8)',
          textAlign: 'center',
        }}
      >
        <h2 style={{ margin: 0, fontSize: 16 }}>
          {tz('ClearRoll ran into an unexpected interface error.', 'ClearRoll 遇到了意外的界面错误。')}
        </h2>
        <p style={{ margin: 0, opacity: 0.75, maxWidth: 520, fontSize: 13 }}>
          {this.state.error.message || String(this.state.error)}
        </p>
        <p style={{ margin: 0, opacity: 0.6, maxWidth: 520, fontSize: 12 }}>
          {tz('The error details were written to the application log. Reloading restores the window without touching your photographs.', '错误详情已写入应用日志。重新加载窗口不会影响你的原图文件。')}
        </p>
        <button
          className="btn"
          onClick={() => window.location.reload()}
          style={{ marginTop: 4 }}
        >
          {tz('Reload window', '重新加载窗口')}
        </button>
      </div>
    );
  }
}

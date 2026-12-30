import React from "react";

export class ErrorBoundary extends React.Component {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div className="sob-shell">
        <div className="sob-classic-placeholder" role="alert">
          <h2>The designer ran into a problem</h2>
          <p className="sob-meta">Saved signatures are unchanged.</p>
          {this.props.onClose ? (
            <button type="button" className="sob-btn primary" onClick={this.props.onClose}>Close designer</button>
          ) : null}
        </div>
      </div>
    );
  }
}

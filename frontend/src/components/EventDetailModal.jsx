import React, { useState, useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import axios from 'axios';
import './EventDetailModal.css';
import { API_KINDS, CopyButton, apiUrl, clickable, errorMessage, formatDuration, formatWhen } from './shared';

const plural = (count, word) => `${count} ${word}${count === 1 ? '' : 's'}`;

const TITLES = {
  clipboard: '📋 Clipboard Event Details',
  activity: '👁️ Activity Event Details',
  command: '⌘ Command Event Details',
};

const ICONS = { clipboard: '📋', activity: '👁️', command: '⌘' };

const NEARBY_MINUTES = 10;

const Item = ({ label, wide, children }) => (
  <div className={`info-item ${wide ? 'full-width' : ''}`}>
    <label>{label}:</label>
    <span>{children}</span>
  </div>
);

// Fetched like the rest of the API, because the image itself refuses to load from other origins
const CopiedImage = ({ eventId }) => {
  const [url, setUrl] = useState(null);
  const [missing, setMissing] = useState(false);

  useEffect(() => {
    let objectUrl;
    let closed = false;
    axios.get(`${apiUrl}/api/clipboard/${eventId}/image`, { responseType: 'blob' })
      .then(({ data }) => {
        if (closed) return;
        objectUrl = URL.createObjectURL(data);
        setUrl(objectUrl);
      })
      .catch(() => setMissing(true));
    return () => {
      closed = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [eventId]);

  if (missing) return <p>🖼️ The image file is no longer there</p>;
  return url && <img className="copied-image" src={url} alt="Copied to the clipboard" />;
};

const ClipboardOverview = ({ data }) => {
  const { basic, raw_data: raw, content_analysis: analysis, activity_context: context } = data;
  return (
    <>
      {basic.has_image && <CopiedImage eventId={data.id} />}
      <div className="raw-content-display">
        <pre>{raw.content || (basic.has_image ? 'No text found in this image' : 'No content')}</pre>
      </div>
      <div className="info-grid">
        {basic.summary && <Item label="Summary" wide>{basic.summary}</Item>}
        {basic.tags.length > 0 && <Item label="Tags" wide>{basic.tags.join(', ')}</Item>}
        <Item label="Content Type">{analysis.icon} {basic.content_type || 'Unknown'}</Item>
        <Item label="Source App">{basic.source_app || 'Unknown'}</Item>
        {context.window && <Item label="Window" wide>{context.window}</Item>}
        <Item label="Length" wide>
          {[
            plural(raw.length, 'character'),
            analysis.word_count > 0 && plural(analysis.word_count, 'word'),
            analysis.line_count > 0 && plural(analysis.line_count, 'line'),
          ].filter(Boolean).join(', ')}
        </Item>
      </div>
    </>
  );
};

const ActivityOverview = ({ data: { basic } }) => (
  <div className="info-grid">
    <Item label="Application">{basic.application || 'Unknown'}</Item>
    <Item label="Window Title" wide>{basic.window_title || 'N/A'}</Item>
    {basic.url && <Item label="URL" wide>{basic.url}</Item>}
  </div>
);

const CommandOverview = ({ data: { basic, duration } }) => (
  <>
    <div className="raw-content-display">
      <pre>{basic.command}</pre>
    </div>
    <div className="info-grid">
      {basic.exit_code == null && !basic.working_directory ? (
        <Item label="Exit code, folder and duration" wide>
          Not recorded. Shell history does not hold them; load shell-hook.sh to save them (see the README).
        </Item>
      ) : (
        <>
          <Item label="Status">
            {basic.exit_code == null ? 'Still running when its terminal closed' : (
              <span className={`status-badge ${basic.success ? 'success' : 'error'}`}>{basic.status} Exit Code: {basic.exit_code}</span>
            )}
          </Item>
          {duration != null && <Item label="Duration">{formatDuration(duration)}</Item>}
          <Item label="Working Directory" wide>{basic.working_directory || 'N/A'}</Item>
        </>
      )}
    </div>
  </>
);

const OVERVIEWS = { clipboard: ClipboardOverview, activity: ActivityOverview, command: CommandOverview };

// Not written inside Nearby: a new function each time would scroll back whenever the list behind it refreshes
const showRow = (row) => row?.scrollIntoView({ block: 'center' });

// Copies, windows and commands from just before and after this event
const Nearby = ({ timestamp, eventType, eventId, onOpen }) => {
  const [items, setItems] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    axios.get(`${apiUrl}/api/timeline`, { params: { at: timestamp, minutes: NEARBY_MINUTES } })
      .then(({ data }) => setItems(data.data))
      .catch((err) => setError(errorMessage(err)));
  }, [timestamp]);

  if (error) return <div className="error-message">Error: {error}</div>;
  if (!items) return <div className="loading">Loading...</div>;
  return (
    <>
      <h4>{NEARBY_MINUTES} minutes before and after</h4>
      <div className="nearby-list">
        {items.map((item) => {
          const current = item.type === eventType && item.id === eventId;
          return (
            <div
              key={`${item.type}-${item.id}`}
              ref={current ? showRow : undefined}
              className={`nearby-item ${current ? 'current' : ''}`}
              {...(current ? {} : clickable(() => onOpen(item.type, item.id)))}
            >
              <span className="nearby-time">{formatWhen(item.timestamp)}</span>
              <span>{ICONS[item.type]}</span>
              <span className="nearby-text">
                {item.summary || '(image without text)'}
                <small>{item.title}</small>
              </span>
            </div>
          );
        })}
      </div>
    </>
  );
};

const EventDetailModal = ({ eventId, eventType, onClose, onDeleted, onOpen }) => {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [activeTab, setActiveTab] = useState('overview');
  const [confirmDelete, setConfirmDelete] = useState(false);
  const content = useRef(null);
  const pressedOutside = useRef(false);
  const address = `${apiUrl}/api/${API_KINDS[eventType]}/${eventId}`;

  useEffect(() => {
    axios.get(`${address}/details`)
      .then((response) => setData(response.data))
      .catch((err) => setError(errorMessage(err)));
  }, [address]);

  // Escape closes, and the keyboard goes back to where it was
  const close = useRef(onClose);
  useEffect(() => { close.current = onClose; });
  useEffect(() => {
    const before = document.activeElement;
    const page = document.getElementById('root');
    content.current?.focus();
    page.inert = true;  // Tab stays in this window
    const handleKey = (e) => { if (e.key === 'Escape') close.current(); };
    document.addEventListener('keydown', handleKey);
    return () => {
      document.removeEventListener('keydown', handleKey);
      page.inert = false;
      before?.focus?.();
    };
  }, []);

  // First click asks, second click deletes
  const handleDelete = async () => {
    if (!confirmDelete) {
      setConfirmDelete(true);
      return;
    }
    try {
      await axios.delete(address);
      onDeleted(eventType, eventId);
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  const Overview = OVERVIEWS[eventType];
  const tabs = { overview: '📊 Overview', nearby: '🕒 Around this moment', metadata: '⚙️ Metadata' };

  return createPortal(
    <div
      className="modal-overlay"
      // Only a click that also began here: selecting text may end outside the window
      onMouseDown={(e) => { pressedOutside.current = e.target === e.currentTarget; }}
      onClick={() => pressedOutside.current && onClose()}
    >
      <div
        className="modal-content"
        role="dialog"
        aria-modal="true"
        aria-label={TITLES[eventType]}
        tabIndex={-1}
        ref={content}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-header">
          <h2>{TITLES[eventType]}</h2>
          {data && (
            <>
              <div className="modal-timestamp">{new Date(data.timestamp || data.created_at).toLocaleString()}</div>
              {data.basic?.has_image && <CopyButton eventType="clipboard" eventId={data.id} label="🖼️ Copy picture" />}
              {eventType === 'clipboard' && data.raw_data.content && (
                <CopyButton text={data.raw_data.content} label={data.basic.has_image ? '📄 Copy text' : undefined} />
              )}
              {eventType === 'command' && <CopyButton text={data.basic.command} />}
              <button className={`modal-delete ${confirmDelete ? 'confirm' : ''}`} onClick={handleDelete}>
                {confirmDelete ? 'Click again to delete' : '🗑️ Delete'}
              </button>
            </>
          )}
          <button className="modal-close" onClick={onClose} aria-label="Close">✕</button>
        </div>

        {error && <div className="error-message">Error: {error}</div>}
        {!data && !error && <div className="loading">Loading event details...</div>}

        {data && (
          <>
            <div className="modal-tabs">
              {Object.entries(tabs).map(([tab, label]) => (
                <button
                  key={tab}
                  className={`modal-tab ${activeTab === tab ? 'active' : ''}`}
                  onClick={() => setActiveTab(tab)}
                >
                  {label}
                </button>
              ))}
            </div>

            <div className="modal-body">
              <div className="tab-content">
                {activeTab === 'overview' && <Overview data={data} />}
                {activeTab === 'nearby' && (
                  <Nearby timestamp={data.timestamp} eventType={eventType} eventId={eventId} onOpen={onOpen} />
                )}
                {activeTab === 'metadata' && (
                  <div className="metadata-display">
                    <pre>{JSON.stringify(data.full_metadata || {}, null, 2)}</pre>
                  </div>
                )}
              </div>
            </div>
          </>
        )}
      </div>
    </div>,
    document.body
  );
};

export default EventDetailModal;

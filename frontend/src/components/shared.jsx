import React, { useState } from 'react';
import axios from 'axios';

export const apiUrl = import.meta.env.REACT_APP_API_URL || 'http://localhost:8000';

// Names of each event type in API addresses
export const API_KINDS = { clipboard: 'clipboard', activity: 'activity', command: 'commands' };

// The time for today, with the date for older days
export const formatWhen = (timestamp) => {
  if (!timestamp) return 'N/A';
  const date = new Date(timestamp);
  return date.toDateString() === new Date().toDateString()
    ? date.toLocaleTimeString()
    : date.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
};

export const formatDuration = (ms) => {
  if (ms < 1000) return `${ms} ms`;
  const seconds = Math.round(ms / 100) / 10;
  if (seconds < 60) return `${seconds} s`;
  const whole = Math.round(ms / 1000);
  return `${Math.floor(whole / 60)} min ${whole % 60} s`;
};

// The API's own message when it sent one
export const errorMessage = (err) => err.response?.data?.error
  || (err.request && !err.response ? `Cannot reach the API at ${apiUrl}` : err.message);

// Makes a card work with the keyboard as well as the mouse
export const clickable = (onClick) => ({
  onClick,
  role: 'button',
  tabIndex: 0,
  onKeyDown: (e) => {
    if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) {
      e.preventDefault();
      onClick();
    }
  },
});

// Lists hold shortened text, so the full text is fetched when it is not passed in
export const CopyButton = ({ eventType, eventId, text, label = '📄 Copy' }) => {
  const [state, setState] = useState('idle');

  const handleCopy = async (e) => {
    e.stopPropagation();
    try {
      let full = text;
      if (full === undefined) {
        const { data } = await axios.get(`${apiUrl}/api/${API_KINDS[eventType]}/${eventId}/details`);
        full = eventType === 'clipboard' ? data.raw_data.content : data.basic.command;
        if (data.basic.has_image) {
          const image = await axios.get(`${apiUrl}/api/clipboard/${eventId}/image`, { responseType: 'blob' });
          await navigator.clipboard.write([new ClipboardItem({ 'image/png': image.data })]);
          full = null;
        }
      }
      if (full !== null) await navigator.clipboard.writeText(full);
      setState('copied');
    } catch {
      setState('failed');
    }
    setTimeout(() => setState('idle'), 1500);
  };

  return (
    <button type="button" className="copy-button" onClick={handleCopy}>
      {{ idle: label, copied: '✅ Copied', failed: '⚠️ Not copied' }[state]}
    </button>
  );
};

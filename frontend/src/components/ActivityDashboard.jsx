import React, { useState, useEffect, useCallback, useRef } from 'react';
import axios from 'axios';
import './ActivityDashboard.css';
import EnhancedClipboardCard from './EnhancedClipboardCard';
import EventDetailModal from './EventDetailModal';
import { API_KINDS, CopyButton, apiUrl, clickable, errorMessage, formatDuration, formatWhen } from './shared';

const PAGE = 50;
const SEARCH_LIMIT = 50;
const REFRESH_MS = 10000;

const CAPTURE_STATES = {
  running: ['🟢 Capturing', 'New copies, windows and commands are being saved'],
  paused: ['⏸️ Paused', 'Nothing is saved until you run ./capture.sh resume'],
  stopped: ['🔴 Not capturing', 'Nothing is saved until you run ./capture.sh'],
};

// Lists by event type, each { items, total } once loaded
const LIST_TABS = { clipboard: 'clipboard', activity: 'activity', commands: 'command' };

const ActivityDashboard = () => {
  const [activeTab, setActiveTab] = useState('clipboard');
  const [lists, setLists] = useState({});
  const [searchResults, setSearchResults] = useState([]);
  const [semanticResults, setSemanticResults] = useState([]);
  const [searchedFor, setSearchedFor] = useState(null);
  const [stats, setStats] = useState(null);
  const [searching, setSearching] = useState(false);
  const [loadError, setLoadError] = useState(null);
  const [searchError, setSearchError] = useState(null);
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedEvent, setSelectedEvent] = useState(null); // {eventId, eventType}
  const [hours, setHours] = useState(24);
  const [limit, setLimit] = useState(PAGE);
  const [filterText, setFilterText] = useState('');
  const [filter, setFilter] = useState(''); // filterText, once typing pauses
  const [contentType, setContentType] = useState('');
  const [failedOnly, setFailedOnly] = useState(false);
  const [capture, setCapture] = useState(null); // {state, last_seen}
  const latestLoad = useRef(0);
  const loadingSince = useRef(0); // 0 when nothing is on its way
  const latestSearch = useRef(0);

  const openEvent = (eventType, eventId) => setSelectedEvent({ eventType, eventId });

  const changeTab = (tab) => {
    setActiveTab(tab);
    setLimit(PAGE);
    setLoadError(null);
  };

  // Load what the current tab shows. A slower answer to an older question is ignored.
  const load = useCallback(async () => {
    const thisLoad = ++latestLoad.current;
    const eventType = LIST_TABS[activeTab];
    loadingSince.current = 0;
    if (!eventType && activeTab !== 'stats') return;
    loadingSince.current = Date.now();
    try {
      if (eventType) {
        const params = { limit, hours };
        if (filter) params.search = filter;
        if (eventType === 'clipboard' && contentType) params.content_type = contentType;
        if (eventType === 'command' && failedOnly) params.exit_code = 1;
        const { data } = await axios.get(`${apiUrl}/api/${API_KINDS[eventType]}`, { params });
        if (thisLoad !== latestLoad.current) return;
        setLists((current) => ({ ...current, [eventType]: { items: data.data, total: data.pagination.total } }));
      } else {
        const { data } = await axios.get(`${apiUrl}/api/stats`, { params: { hours } });
        if (thisLoad !== latestLoad.current) return;
        setStats(data);
      }
      setLoadError(null);
    } catch (err) {
      if (thisLoad === latestLoad.current) setLoadError(errorMessage(err));
    } finally {
      if (thisLoad === latestLoad.current) loadingSince.current = 0;
    }
  }, [activeTab, limit, hours, filter, contentType, failedOnly]);

  const loadCapture = useCallback(() => axios.get(`${apiUrl}/api/capture`)
    .then(({ data }) => setCapture(data))
    .catch(() => setCapture(null)), []); // The list says why the API cannot be reached

  // Now, and again every few seconds while the page is visible
  useEffect(() => {
    load();
    loadCapture();
    const timer = setInterval(() => {
      if (document.hidden) return;
      // Asking again would throw away a slow answer; one that never comes is given up on after a minute
      if (Date.now() - loadingSince.current > 60000) load();
      loadCapture();
    }, REFRESH_MS);
    return () => clearInterval(timer);
  }, [load, loadCapture]);

  useEffect(() => {
    const timer = setTimeout(() => setFilter(filterText.trim()), 300);
    return () => clearTimeout(timer);
  }, [filterText]);

  // Drop a deleted event from every list it may be in
  const handleEventDeleted = (eventType, eventId) => {
    setLists((current) => current[eventType]?.items.some((event) => event.id === eventId) ? {
      ...current,
      [eventType]: {
        items: current[eventType].items.filter((event) => event.id !== eventId),
        total: current[eventType].total - 1,
      },
    } : current);
    setSearchResults((results) => results.filter((r) => !(r.type === eventType && r.id === eventId)));
    setSemanticResults((results) => results.filter((r) => !(r.type === eventType && r.event.id === eventId)));
    setSelectedEvent(null);
    load();  // A refresh asked for before the delete would bring it back
  };

  const search = async (byMeaning) => {
    const query = searchQuery.trim();
    if (!query) return;
    const thisSearch = ++latestSearch.current; // As in load: a slower answer to older words is ignored
    setSearching(true);
    setSearchError(null);
    setActiveTab('search');
    setSearchResults([]);
    setSemanticResults([]);
    setSearchedFor(query);
    try {
      if (byMeaning) {
        const { data } = await axios.post(`${apiUrl}/api/search/semantic`, { query, limit: 20, min_similarity: 0.2 });
        if (thisSearch !== latestSearch.current) return;
        setSemanticResults(data.results);
      } else {
        const { data } = await axios.post(`${apiUrl}/api/search`, { query, limit: SEARCH_LIMIT });
        if (thisSearch !== latestSearch.current) return;
        setSearchResults(data.data);
      }
    } catch (err) {
      if (thisSearch === latestSearch.current) setSearchError(`Search failed: ${errorMessage(err)}`);
    } finally {
      if (thisSearch === latestSearch.current) setSearching(false);
    }
  };

  const eventType = LIST_TABS[activeTab];
  const list = lists[eventType];
  const filtered = Boolean(filter || (eventType === 'clipboard' && contentType) || (eventType === 'command' && failedOnly));
  const [error, setError] = activeTab === 'search' ? [searchError, setSearchError] : [loadError, setLoadError];
  const loading = !error && ((activeTab === 'search' && searching) || (eventType && !list) || (activeTab === 'stats' && !stats));

  const renderFilters = () => (
    <div className="list-filters">
      <input
        type="text"
        className="list-filter-text"
        placeholder="Filter this list..."
        aria-label="Filter this list"
        value={filterText}
        onChange={(e) => setFilterText(e.target.value)}
      />
      {eventType === 'clipboard' && (
        <select className="filter-select" aria-label="Kind of copy" value={contentType} onChange={(e) => setContentType(e.target.value)}>
          <option value="">All kinds</option>
          <option value="text">📝 Text</option>
          <option value="url">🔗 Links</option>
          <option value="code">💻 Code</option>
          <option value="json">📋 JSON</option>
          <option value="image">🖼️ Images</option>
        </select>
      )}
      {eventType === 'command' && (
        <label className="failed-only">
          <input type="checkbox" checked={failedOnly} onChange={(e) => setFailedOnly(e.target.checked)} /> Failed only
        </label>
      )}
      {list && <span className="list-count">{list.items.length} of {list.total}</span>}
    </div>
  );

  const renderEmpty = (what) => (
    <p className="empty-state">
      {filtered ? `No ${what} match this filter` : `No ${what} in this period. Is ./capture.sh running?`}
    </p>
  );

  const renderLoadMore = () => list.items.length < list.total && (
    <button className="load-more-button" onClick={() => setLimit(limit + PAGE)}>
      ⬇️ Load more
    </button>
  );

  return (
    <div className="activity-dashboard">
      {/* Header */}
      <div className="dashboard-header">
        <div className="dashboard-title">
          <h1>Activity Dashboard</h1>
          {capture && (
            <span className={`capture-state ${capture.state}`} title={CAPTURE_STATES[capture.state][1]}>
              {CAPTURE_STATES[capture.state][0]}
              {capture.state === 'stopped' && capture.last_seen && ` since ${formatWhen(capture.last_seen)}`}
            </span>
          )}
        </div>
        <div className="header-controls">
          <select 
            value={hours}
            onChange={(e) => { setHours(parseInt(e.target.value)); setLimit(PAGE); }}
            className="filter-select"
            aria-label="Period"
          >
            <option value={1}>Last 1h</option>
            <option value={6}>Last 6h</option>
            <option value={24}>Last 24h</option>
            <option value={168}>Last 7d</option>
            <option value={720}>Last 30d</option>
            <option value={876000}>All time</option>
          </select>
          
          <div className="search-box">
            <input
              type="text"
              placeholder="Search by meaning..."
              aria-label="Search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') search(!e.shiftKey);
              }}
              className="search-input"
              title="Press Enter to search by meaning, Shift+Enter to find exact words anywhere"
            />
            <button onClick={() => search(true)} className="search-button" title="Search by meaning" aria-label="Search by meaning">🧠</button>
            <button onClick={() => search(false)} className="search-button" title="Search exact words" aria-label="Search exact words">🔍</button>
          </div>
        </div>
      </div>

      {/* Error message */}
      {error && (
        <div className="error-banner">
          ⚠️ {error}
          <button onClick={() => setError(null)} className="close-error">✕</button>
        </div>
      )}

      {/* Tab navigation */}
      <div className="tab-navigation">
        <button 
          className={`tab-button ${activeTab === 'clipboard' ? 'active' : ''}`}
          onClick={() => changeTab('clipboard')}
        >
          📋 Clipboard
        </button>
        <button 
          className={`tab-button ${activeTab === 'activity' ? 'active' : ''}`}
          onClick={() => changeTab('activity')}
        >
          👁️ Activity
        </button>
        <button 
          className={`tab-button ${activeTab === 'commands' ? 'active' : ''}`}
          onClick={() => changeTab('commands')}
        >
          ⌘ Commands
        </button>
        <button 
          className={`tab-button ${activeTab === 'stats' ? 'active' : ''}`}
          onClick={() => changeTab('stats')}
        >
          📊 Stats
        </button>
        <button 
          className={`tab-button ${activeTab === 'search' ? 'active' : ''}`}
          onClick={() => changeTab('search')}
        >
          🔎 Search
        </button>
      </div>

      {/* Loading spinner */}
      {loading && (
        <div className="loading-spinner">
          <div className="spinner"></div>
          <p>Loading...</p>
        </div>
      )}

      {/* Tab content */}
      {!loading && (
        <>
          {/* Clipboard Tab */}
          {activeTab === 'clipboard' && list && (
            <div className="tab-content clipboard-tab">
              <h2>📋 Clipboard Events</h2>
              {renderFilters()}
              {list.items.length === 0 ? renderEmpty('copies') : (
                <div className="events-list">
                  {list.items.map((event) => (
                    <EnhancedClipboardCard
                      key={event.id}
                      event={event}
                      onDetailClick={openEvent}
                    />
                  ))}
                </div>
              )}
              {renderLoadMore()}
            </div>
          )}

          {/* Activity Tab */}
          {activeTab === 'activity' && list && (
            <div className="tab-content activity-tab">
              <h2>👁️ Activity Timeline</h2>
              {renderFilters()}
              {list.items.length === 0 ? renderEmpty('windows') : (
                <div className="events-timeline">
                  {list.items.map((event) => (
                    <div
                      key={event.id}
                      className="timeline-item"
                      {...clickable(() => openEvent('activity', event.id))}
                    >
                      <div className="timeline-time">{formatWhen(event.timestamp)}</div>
                      <div className="timeline-content">
                        <div className="app-name">📲 {event.application}</div>
                        <div className="window-title">{event.window_title}</div>
                        {event.url && (
                          <div className="window-url">🌐 {event.url}</div>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
              {renderLoadMore()}
            </div>
          )}

          {/* Commands Tab */}
          {activeTab === 'commands' && list && (
            <div className="tab-content commands-tab">
              <h2>⌘ Command History</h2>
              {renderFilters()}
              {list.items.length === 0 ? renderEmpty('commands') : (
                <div className="commands-list">
                  {list.items.map((event) => (
                    <div
                      key={event.id}
                      className="command-item"
                      {...clickable(() => openEvent('command', event.id))}
                    >
                      <div className="command-header">
                        <span className="command-time">{formatWhen(event.timestamp)}</span>
                        {event.exit_code != null ? (
                          <span className={`exit-code ${event.exit_code === 0 ? 'success' : 'error'}`}>
                            {event.exit_code === 0 ? '✅' : '❌'} Exit {event.exit_code}
                            {event.full_metadata?.duration != null && ` · ${formatDuration(event.full_metadata.duration)}`}
                          </span>
                        ) : event.full_metadata?.duration != null && (
                          <span className="exit-code">⏹️ {formatDuration(event.full_metadata.duration)}</span>
                        )}
                        <CopyButton text={event.command} />
                      </div>
                      <div className="command-body">
                        <code className="command-text">{event.command}</code>
                        {event.working_dir && (
                          <div className="command-dir">📂 {event.working_dir}</div>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
              {renderLoadMore()}
            </div>
          )}

          {/* Stats Tab */}
          {activeTab === 'stats' && stats && (
            <div className="tab-content stats-tab">
              <h2>📊 Statistics</h2>
              <div className="stats-grid">
                <div className="stat-card">
                  <div className="stat-number">{stats.counts.clipboard}</div>
                  <div className="stat-label">Clipboard Events</div>
                </div>
                <div className="stat-card">
                  <div className="stat-number">{stats.counts.activity}</div>
                  <div className="stat-label">Activity Events</div>
                </div>
                <div className="stat-card">
                  <div className="stat-number">{stats.counts.commands}</div>
                  <div className="stat-label">Commands</div>
                </div>
                <div className="stat-card">
                  <div className="stat-number">{stats.counts.ocr}</div>
                  <div className="stat-label">OCR Results</div>
                </div>
                <div className="stat-card highlight">
                  <div className="stat-number">{stats.counts.total}</div>
                  <div className="stat-label">Total Events</div>
                </div>
              </div>

              {stats.top_applications && stats.top_applications.length > 0 && (
                <div className="stats-section">
                  <h3>Top Applications</h3>
                  <div className="stats-list">
                    {stats.top_applications.map((app, idx) => (
                      <div key={idx} className="stats-item">
                        <div className="stats-item-name">{app.app || 'Unknown App'}</div>
                        <div className="stats-item-bar">
                          <div 
                            className="stats-item-fill"
                            style={{width: `${(app.count / Math.max(...stats.top_applications.map(a => a.count))) * 100}%`}}
                          ></div>
                          <span className="stats-item-count">{app.count}</span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {stats.top_clipboard_sources && stats.top_clipboard_sources.length > 0 && (
                <div className="stats-section">
                  <h3>Top Clipboard Sources</h3>
                  <div className="stats-list">
                    {stats.top_clipboard_sources.map((app, idx) => (
                      <div key={idx} className="stats-item">
                        <div className="stats-item-name">{app.app || 'Unknown App'}</div>
                        <div className="stats-item-bar">
                          <div 
                            className="stats-item-fill"
                            style={{width: `${(app.count / Math.max(...stats.top_clipboard_sources.map(a => a.count))) * 100}%`}}
                          ></div>
                          <span className="stats-item-count">{app.count}</span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Search Results Tab */}
          {activeTab === 'search' && (
            <div className="tab-content search-tab">
              <h2>🔎 Search{searchedFor && `: "${searchedFor}"`}</h2>
              
              {/* Semantic Results */}
              {semanticResults.length > 0 && (
                <div className="search-results-section">
                  <h3>🧠 Semantic Results ({semanticResults.length})</h3>
                  <div className="search-results">
                    {semanticResults.map((result, idx) => (
                      <div
                        key={idx}
                        className="search-result-card semantic-result"
                        {...clickable(() => openEvent(result.type, result.event.id))}
                      >
                        <div className="result-header">
                          <span className="result-type">{result.type}</span>
                          <span className="result-relevance">
                            Similarity: {(result.similarity * 100).toFixed(1)}%
                          </span>
                          {result.type !== 'activity' && <CopyButton eventType={result.type} eventId={result.event.id} />}
                        </div>
                        <div className="result-title">
                          {{ clipboard: result.event.app, activity: result.event.application, command: 'Command' }[result.type] || 'Unknown App'}
                        </div>
                        <div className="result-summary">
                          {result.event.content || result.event.window_title || result.event.command}
                        </div>
                        <div className="result-tags">
                          {(result.event.tags || []).map((tag, i) => (
                            <span key={i} className="result-tag">{tag}</span>
                          ))}
                        </div>
                        <div className="result-time">{formatWhen(result.event.timestamp)}</div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
              
              {/* Keyword Results */}
              {searchResults.length > 0 && (
                <div className="search-results-section">
                  <h3>🔍 Keyword Results ({searchResults.length < SEARCH_LIMIT ? searchResults.length : `the newest ${SEARCH_LIMIT}`})</h3>
                  <div className="search-results">
                    {searchResults.map((result, idx) => (
                      <div
                        key={idx}
                        className="search-result-card"
                        {...clickable(() => openEvent(result.type, result.id))}
                      >
                        <div className="result-header">
                          <span className="result-type">{result.type}</span>
                          {result.type !== 'activity' && <CopyButton eventType={result.type} eventId={result.id} />}
                        </div>
                        <div className="result-title">{result.title}</div>
                        <div className="result-summary">{result.summary}</div>
                        {result.tags && result.tags.length > 0 && (
                          <div className="result-tags">
                            {result.tags.map((tag, i) => (
                              <span key={i} className="result-tag">{tag}</span>
                            ))}
                          </div>
                        )}
                        <div className="result-time">{formatWhen(result.timestamp)}</div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
              
              {searchResults.length === 0 && semanticResults.length === 0 && (
                <p className="empty-state">
                  {searchedFor && !error
                    ? 'Nothing found. Try other words, or the other kind of search (Enter or Shift+Enter).'
                    : 'Type in the search box above. Enter searches by meaning, Shift+Enter finds exact words.'}
                </p>
              )}
            </div>
          )}
        </>
      )}

      {/* Detail Modal */}
      {selectedEvent && (
        <EventDetailModal
          key={`${selectedEvent.eventType}-${selectedEvent.eventId}`}
          eventId={selectedEvent.eventId}
          eventType={selectedEvent.eventType}
          onClose={() => setSelectedEvent(null)}
          onOpen={openEvent}
          onDeleted={handleEventDeleted}
        />
      )}
    </div>
  );
};

export default ActivityDashboard;

from flask import Flask, jsonify, render_template, send_from_directory
import sqlite3
import os

app = Flask(__name__)
DB_FILE = 'audio_events.db'
RECORDINGS_DIR = os.path.abspath('recordings')

def query_db(query, args=(), one=False):
    # The database connection needs to be thread-safe for Flask
    conn = sqlite3.connect(DB_FILE, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute(query, args)
    rv = cur.fetchall()
    conn.close()
    return (rv[0] if rv else None) if one else rv

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/events')
def get_events():
    events = query_db("""
        SELECT e.*, COUNT(k.id) as knock_count
        FROM events e
        LEFT JOIN knocks k ON e.id = k.event_id
        GROUP BY e.id
        ORDER BY e.timestamp DESC
    """)
    return jsonify([dict(ix) for ix in events])

@app.route('/api/events/<int:event_id>/knocks')
def get_knocks(event_id):
    knocks = query_db("SELECT * FROM knocks WHERE event_id = ? ORDER BY timestamp_in_file ASC", [event_id])
    return jsonify([dict(ix) for ix in knocks])

@app.route('/recordings/<path:filename>')
def download_file(filename):
    return send_from_directory(RECORDINGS_DIR, filename)


if __name__ == '__main__':
    # First, run the database script to ensure the DB is up to date.
    import database
    database.main()
    
    app.run(debug=True, port=5001)
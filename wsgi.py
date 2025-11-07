import os
from server import app

# Expose as module-level variable for Gunicorn
application = app

if __name__ == "__main__":
    # Local debug runner (optional)
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=True)

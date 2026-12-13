import os

os.environ["API_KEY"] = "unit-test-key-only-not-for-production"
os.environ["X_ACCEL"] = "false"
os.environ["PUBLIC_BASE_URL"] = "http://testserver"

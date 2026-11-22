"""Interactive smoke test for zepp-gateway (email/password prompt, no .env needed)."""

from __future__ import annotations

import getpass
import sys

from zepp_gateway import ZeppGateway


def main() -> int:
    print("=== Zepp Gateway Interactive Smoke Test ===")
    email = input("Zepp Email: ").strip()
    if not email:
        print("Email is required.")
        return 1
    password = getpass.getpass("Zepp Password: ")
    if not password:
        print("Password is required.")
        return 1
    country = input("Country Code [KR]: ").strip() or "KR"

    gw = ZeppGateway(email=email, password=password, country=country)

    print("\n[1/4] Auth: Logging in and obtaining unified token...")
    cred = gw.auth.get_credential()
    masked = f"{cred.app_token[:6]}...{cred.app_token[-4:]}" if len(cred.app_token) > 10 else "***"
    print(
        f"  OK | user_id={cred.user_id} | region={cred.region_host} "
        f"| source={cred.auth_source} | token={masked}"
    )

    print("\n[2/4] Reader (dhaval_zepp-mcp): Profile, devices & recent workouts...")
    profile = gw.reader.get_profile(include_devices=True)
    print(f"  Profile status: {profile.get('status')}")
    devices = gw.reader.get_devices()
    print(f"  Devices bound: {len(devices)}")
    workouts = gw.reader.list_workouts(limit=3)
    print(f"  Workouts status: {workouts.get('status')}, total: {workouts.get('total')}")
    for w in workouts.get("workouts", []):
        dist = w.get("summary", {}).get("distance_metres")
        print(f"   - {w.get('start_local')} | {w.get('sport')} | dist={dist}m")

    print("\n[3/4] Writer (fjulio_amazfit-mcp): Templates & calendar (reusing same token)...")
    templates = gw.writer.list_workout_templates()
    print(f"  Workout templates: {len(templates)}")
    scheduled = gw.writer.list_scheduled_workouts()
    print(f"  Scheduled workouts (next 10w): {len(scheduled)}")

    print("\n[4/4] Analyzer (matheus_amazfit-mcp): CTL/ATL/TSB & readiness...")
    ff = gw.analyzer.get_fitness_fatigue()
    print(f"  Fitness/Fatigue days computed: {len(ff)}")
    if ff:
        latest = ff[-1]
        print(
            f"  Latest ({latest['date']}): load={latest['load']} "
            f"CTL={latest['ctl']} ATL={latest['atl']} TSB={latest['tsb']}"
        )
    readiness = gw.analyzer.get_readiness_breakdown()
    print(f"  Readiness score: {readiness.get('score')} ({readiness.get('zone')})")

    print("\nAll 4 stages completed!")
    return 0


if __name__ == "__main__":
    sys.exit(main())

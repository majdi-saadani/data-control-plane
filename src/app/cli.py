"""CLI: generate the events of a domain and publish them without going through the API.

Usage (from the repo root, with PYTHONPATH=src):
    python -m app.cli --domain energy --count 20 --seed 42 [--types energy.measurement] [--inject-anomalies] [--dry-run]
"""

import argparse
import json
import uuid
from dataclasses import asdict

from app.api.dependencies import get_domain_events, get_event_publisher
from app.framework.config import get_settings
from app.framework.logging import configure_logging
from app.services.events.envelope import wrap


def main() -> None:
    domain_events = get_domain_events()

    parser = argparse.ArgumentParser(description="Generate synthetic domain events and publish them to Kinesis.")
    parser.add_argument("--domain", required=True, choices=domain_events.domains())
    parser.add_argument("--count", type=int, default=10, help="Scale of the call (default: 10)")
    parser.add_argument("--types", nargs="*", default=None, help="Types to publish (default: all)")
    parser.add_argument("--seed", type=int, default=None, help="Random seed for reproducibility")
    parser.add_argument("--inject-anomalies", action="store_true", help="Inject the domain's data quality issues")
    parser.add_argument("--dry-run", action="store_true", help="Print events without publishing")
    args = parser.parse_args()

    configure_logging()
    call_id = f"cli-{uuid.uuid4()}"
    events = domain_events.generate(args.domain, count=args.count, types=args.types, seed=args.seed,
                                    inject_anomalies=args.inject_anomalies)

    if args.dry_run:
        for event in events:
            print(json.dumps(wrap(event.to_dict(), call_id=call_id, event_type=event.event_type), ensure_ascii=False))
        return

    report = get_event_publisher(get_settings()).publish(events, call_id=call_id)
    print(json.dumps(asdict(report), indent=2))


if __name__ == "__main__":
    main()

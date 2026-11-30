"""T0.5 helper: dump every registered tool so the allowlist uses real names."""
import jarvis.tools as tools

print(f"total registered: {len(tools.REGISTRY)}")
for name, item in sorted(tools.REGISTRY.items()):
    print(
        f"{name:32} | T{int(item.tier)} | taints={item.taints} | "
        f"sensitive={item.sensitive} | module={item.handler.__module__}"
    )

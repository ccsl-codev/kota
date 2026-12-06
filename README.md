# KOTA

KOTA (kNowledge Overhaul and Total Authorship) measures code ownership concentration in each
subsystem of the Linux kernel, at the person layer (truck factor family) and at the firm layer
(elephant factor family), for each upstream release.

## Test

```sh
uv run --python 3.12 pytest
```

Run uv with no `LD_LIBRARY_PATH` set.

## Privacy

Outputs use pseudonymous person ids only. No output, test or log shows a person's name.

## License

Apache License 2.0. See [LICENSE](LICENSE).

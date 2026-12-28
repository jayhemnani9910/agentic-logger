# PostgreSQL 15 on Alpine, as before, plus pgvector. The ready-made pgvector image is Debian: it sorts text in
# another order and uses another user id, which damages a volume made by this one.
FROM postgres:15-alpine AS build
RUN apk add --no-cache build-base git
RUN git clone --quiet --depth 1 --branch v1.0.0 https://github.com/pgvector/pgvector.git /pgvector
# OPTFLAGS empty: the default tunes for the CPU of the machine that builds
RUN cd /pgvector && make -s OPTFLAGS="" with_llvm=no && make -s install with_llvm=no DESTDIR=/out

FROM postgres:15-alpine
COPY --from=build /out/ /

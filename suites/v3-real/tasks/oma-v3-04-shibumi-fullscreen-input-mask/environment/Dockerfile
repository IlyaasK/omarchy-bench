FROM omarchy-sandbox:4.6
USER root
ENV HOME=/home/omarchy OMARCHY_PATH=/usr/share/omarchy
WORKDIR /home/omarchy/shibumi-shell
COPY --chown=omarchy:omarchy shibumi-shell/ ./
RUN chown omarchy:omarchy /home/omarchy/shibumi-shell && \
    runuser -u omarchy -- git -C /home/omarchy/shibumi-shell init -q && \
    runuser -u omarchy -- git -C /home/omarchy/shibumi-shell config user.name "omarchy-bench" && \
    runuser -u omarchy -- git -C /home/omarchy/shibumi-shell config user.email "bench@omarchy.local" && \
    runuser -u omarchy -- sh -c 'printf "*\n" > /home/omarchy/shibumi-shell/.git/info/exclude' && \
    runuser -u omarchy -- env GIT_AUTHOR_DATE=2026-01-01T00:00:00Z GIT_COMMITTER_DATE=2026-01-01T00:00:00Z \
      git -C /home/omarchy/shibumi-shell commit --allow-empty -q -m "bench baseline"
ENTRYPOINT []
CMD ["sleep", "infinity"]

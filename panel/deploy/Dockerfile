FROM scratch
COPY .build/rock-panel /rock-panel
ENV TZ=Asia/Shanghai
EXPOSE 12345
USER 10001:10000
ENTRYPOINT ["/rock-panel"]
CMD ["web"]

#include <dirent.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

static void ensure_log_dir(void)
{
	if (mkdir("/var/log/drydock", 0755) != 0 && errno != EEXIST)
		return;
}

static int read_double(const char *path, double *out)
{
	FILE *file = fopen(path, "r");

	if (!file)
		return -1;
	if (fscanf(file, "%lf", out) != 1) {
		fclose(file);
		return -1;
	}
	fclose(file);
	return 0;
}

static int find_iio(const char *name, char *path, size_t path_len)
{
	DIR *dir = opendir("/sys/bus/iio/devices");
	struct dirent *entry;

	if (!dir)
		return -1;
	while ((entry = readdir(dir)) != NULL) {
		char name_path[512];
		char found[64];
		FILE *file;

		if (strncmp(entry->d_name, "iio:device", 10) != 0)
			continue;
		snprintf(name_path, sizeof(name_path),
			 "/sys/bus/iio/devices/%s/name", entry->d_name);
		file = fopen(name_path, "r");
		if (!file)
			continue;
		if (fgets(found, sizeof(found), file) == NULL) {
			fclose(file);
			continue;
		}
		fclose(file);
		found[strcspn(found, "\n")] = '\0';
		if (strcmp(found, name) == 0) {
			snprintf(path, path_len, "/sys/bus/iio/devices/%s", entry->d_name);
			closedir(dir);
			return 0;
		}
	}
	closedir(dir);
	return -1;
}

static int read_scale(const char *dev, const char *raw_name, double *scale)
{
	char path[512];
	char shared[512];
	const char *base;
	const char *split;
	int dir_len;

	snprintf(path, sizeof(path), "%s/%s", dev, raw_name);
	if (strlen(path) < 4 || strcmp(path + strlen(path) - 4, "_raw") != 0)
		return -1;
	strcpy(path + strlen(path) - 4, "_scale");
	if (read_double(path, scale) == 0)
		return 0;

	/* IIO shared-by-type scales are named in_<type>_scale. */
	base = strrchr(path, '/');
	if (base == NULL || strncmp(base + 1, "in_", 3) != 0)
		return -1;
	split = strchr(base + 4, '_');
	if (split == NULL)
		return -1;
	dir_len = (int)(base - path);
	if (snprintf(shared, sizeof(shared), "%.*s/in_%.*s_scale",
		     dir_len, path, (int)(split - (base + 4)), base + 4) < 0)
		return -1;
	return read_double(shared, scale);
}

static double channel(const char *dev, const char *raw_name)
{
	double raw = 0;
	double scale = 1;
	char path[512];

	snprintf(path, sizeof(path), "%s/%s", dev, raw_name);
	if (read_double(path, &raw) != 0)
		return 0;
	if (read_scale(dev, raw_name, &scale) != 0)
		scale = 1;
	return raw * scale;
}

int main(void)
{
	FILE *out;
	char imu[256];
	char airframe[256];

	ensure_log_dir();
	out = fopen("/var/log/drydock/sensors.log", "a");
	if (!out) {
		perror("sensors.log");
		return 1;
	}
	setvbuf(out, NULL, _IOLBF, 0);

	for (;;) {
		char stamp[64];
		time_t now = time(NULL);
		struct tm tm;
		double gx = 0, gy = 0, gz = 0;
		double rpm[4] = {0, 0, 0, 0};
		double yaw = 0;
		int i;
		static const char *props[] = {
			"in_anglvel0_prop0_raw",
			"in_anglvel1_prop1_raw",
			"in_anglvel2_prop2_raw",
			"in_anglvel3_prop3_raw",
		};

		gmtime_r(&now, &tm);
		strftime(stamp, sizeof(stamp), "%Y-%m-%dT%H:%M:%SZ", &tm);
		if (find_iio("mpu6050", imu, sizeof(imu)) == 0) {
			gx = channel(imu, "in_anglvel_x_raw");
			gy = channel(imu, "in_anglvel_y_raw");
			gz = channel(imu, "in_anglvel_z_raw");
		}
		if (find_iio("airframe0", airframe, sizeof(airframe)) == 0) {
			for (i = 0; i < 4; i++)
				rpm[i] = channel(airframe, props[i]);
			yaw = channel(airframe, "in_angl0_heading_raw") / 100.0;
		}
		fprintf(out,
			"%s object=drone_body gyro_xyz_rads=%.3f,%.3f,%.3f "
			"prop_rpm=%.1f,%.1f,%.1f,%.1f yaw_pitch_roll_deg=%.1f,0.0,0.0\n",
			stamp, gx, gy, gz, rpm[0], rpm[1], rpm[2], rpm[3], yaw);
		fflush(out);
		sleep(1);
	}
}
